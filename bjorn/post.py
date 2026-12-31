"""Open pull requests, within limits that keep Bjorn a polite contributor."""
import json
import re
import time

from .core import TODAY, WORK, cfg, gh, ghj, git, load_bugs, log, save_bugs
from .discover import repo_check
from .gate import pre_post_check

DISCLOSURE = ("\n\n---\nThis fix was found and written with AI assistance ([Bjorn bug finder](https://github.com/MusammatA/bjorn-bugfinder)), "
              "then reproduced in a sandbox, independently confirmed, tested and reviewed before submission. "
              "A human is responsible for it and will answer review comments.")


def can_post(repo):
    """'' if a pull request to repo is allowed now, else why not."""
    p, me = cfg()["posting"], cfg()["github_user"]
    bugs = load_bugs()
    if sum(1 for b in bugs if b.get("pr_opened") == TODAY) >= p["max_prs_per_day"]:
        return f"daily limit of {p['max_prs_per_day']} pull requests reached"
    open_here = ghj("pr", "list", "-R", repo, "--author", me, "--state", "open", "--json", "number") or []
    if len(open_here) >= p["max_open_prs_per_repo"]:
        return f"already {len(open_here)} open pull request(s) of yours in {repo}"
    info, why = repo_check(repo)                       # rules can change between finding and posting
    if not info:
        return why
    return ""


def post(b):
    c = cfg()
    me = c["github_user"]
    why = can_post(b["repo"])
    if why:
        return log(f"not posting {b['id']} yet: {why}")
    clone = WORK / "contrib" / b["id"]
    branch = f"fix/{b['id']}"
    default = gh("repo", "view", b["repo"], "--json", "defaultBranchRef", "--jq", ".defaultBranchRef.name").stdout.strip() or "main"
    git("fetch", "-q", "origin", default, cwd=clone)
    if git("rebase", "-q", f"origin/{default}", cwd=clone, check=False).returncode:
        git("rebase", "--abort", cwd=clone, check=False)
        return _set(b, status="approved", note="project changed; fix will be rewritten")
    why = pre_post_check(b, clone, default)
    if why:
        log(f"not posting {b['id']}: {why}")
        return _set(b, status="covered upstream" if why.startswith("covered upstream") else "approved", note=why)
    name = b["repo"].split("/")[1]
    fork = gh("api", f"repos/{me}/{name}", "--jq", ".full_name").stdout.strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", fork):
        gh("repo", "fork", b["repo"], "--clone=false")
        time.sleep(8)
        fork = f"{me}/{name}"
    git("push", "-q", "-f", f"https://github.com/{fork}.git", f"{branch}:{branch}", cwd=clone)
    body = b["pr"]["body"].rstrip()
    if b["pr"].get("unproven"):
        body += "\n\nNot covered by the tests:\n" + "\n".join(f"- {u}" for u in b["pr"]["unproven"])
    m = re.search(r"/issues/(\d+)", b.get("issue_url") or "")
    if m and f"#{m.group(1)}" not in body:
        body = f"Fixes #{m.group(1)}\n\n" + body
    if c["posting"]["ai_disclosure"]:
        body += DISCLOSURE
    r = gh("pr", "create", "-R", b["repo"], "--base", default, "--head", f"{me}:{branch}", "--title", b["pr"]["title"], "--body", body)
    if r.returncode:
        return _set(b, status="send failed", note=(r.stderr or r.stdout)[-300:])
    url = r.stdout.strip().splitlines()[-1]
    log(f"pull request opened: {url}")
    return _set(b, status="pr opened", pr_url=url, pr_opened=TODAY)


def _set(b, **kw):
    bugs = load_bugs()
    for x in bugs:
        if x["id"] == b["id"]:
            x.update(kw)
    save_bugs(bugs)


def post_ready(force_id=None):
    """auto_post: send every ready fix (within limits). Otherwise only the one you name with `bjorn send <id>`."""
    for b in load_bugs():
        if b["status"] != "ready":
            continue
        if force_id and b["id"] != force_id:
            continue
        if not force_id and not cfg()["posting"]["auto_post"]:
            log(f"ready to send (auto_post is off): {b['id']}  ->  bjorn send {b['id']}")
            continue
        post(b)


def check_outcomes():
    """Track merged/closed pull requests, and flag reviews that need a human now."""
    from .report import emergency, human_flags
    bugs = load_bugs()
    for b in bugs:
        if b["status"] != "pr opened":
            continue
        j = ghj("pr", "view", b["pr_url"], "--json", "state,reviewDecision,comments,reviews") or {}
        if j.get("state") == "MERGED":
            b["status"], b["merged_on"] = "merged", TODAY
            log(f"merged: {b['pr_url']}")
        elif j.get("state") == "CLOSED":
            b["status"], b["closed_on"] = "pr closed", TODAY
        flags = human_flags(j.get("comments", []) + j.get("reviews", []))
        if flags:
            emergency(f"flag:{b['pr_url']}", f"a maintainer raised a concern on {b['repo']}",
                      [b["pr_url"], "", "What they said:"] + [f"  {t[:400]}" for t in flags[-3:]])
        elif j.get("reviewDecision") == "CHANGES_REQUESTED" and b["status"] == "pr opened":
            emergency(f"changes:{b['pr_url']}", f"changes requested on {b['repo']}", [b["title"], b["pr_url"]])
    save_bugs(bugs)
