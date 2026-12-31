"""Hunt one project for real bugs, then verify every candidate four ways before it is recorded.

1. The hunter's own reproduction script is run by us, in a no-network sandbox.
2. A different agent confirms the bug independently, with its own reproduction.
3. A duplicate search makes sure nobody reported or fixed it already.
4. A judge tries hard to refute it (intended behaviour? unreachable? already fixed?).
"""
import json

from .core import TODAY, WORK, agent, cfg, git, load, load_bugs, log, run_repro, save, save_bugs
from .discover import next_target

CAND = {"type": "object", "additionalProperties": False, "required": ["candidates"], "properties": {
    "candidates": {"type": "array", "items": {"type": "object", "additionalProperties": False,
        "required": ["id", "title", "file", "line", "claim", "trigger", "repro_command", "static_only", "issue_url"],
        "properties": {"id": {"type": "string"}, "title": {"type": "string"}, "file": {"type": "string"}, "line": {"type": "integer"},
                       "claim": {"type": "string"}, "trigger": {"type": "string"}, "repro_command": {"type": "string"},
                       "static_only": {"type": "boolean"}, "issue_url": {"type": "string"}}}}}}
INDEP = {"type": "object", "additionalProperties": False, "required": ["verdict", "reasoning", "repro_command"], "properties": {
    "verdict": {"type": "string", "enum": ["confirmed", "refuted", "unsure"]}, "reasoning": {"type": "string"},
    "repro_command": {"type": "string"}}}
DUP = {"type": "object", "additionalProperties": False, "required": ["duplicate", "links"], "properties": {
    "duplicate": {"type": "boolean"}, "links": {"type": "array", "items": {"type": "string"}}}}
JUDGE = {"type": "object", "additionalProperties": False,
         "required": ["verdict", "why", "what_breaks", "fix", "fix_size", "acceptance", "fix_checked", "fix_unchecked_reason"], "properties": {
    "verdict": {"type": "string", "enum": ["confirmed", "refuted", "unsure"]}, "why": {"type": "string"},
    "what_breaks": {"type": "string"}, "fix": {"type": "string"},
    "fix_size": {"type": "string", "enum": ["tiny", "small", "medium", "large"]},
    "acceptance": {"type": "string", "enum": ["high", "medium", "low"]},
    "fix_checked": {"type": "boolean"}, "fix_unchecked_reason": {"type": "string"}}}

RULES = """Rules:
- Only report bugs you can point to in the code (file path relative to the repo root, line number).
- Each bug needs a minimal reproduction under _repros/<id>/ that runs offline in under 2 minutes, needs no GPU, no network
  and no model download, and prints exactly BUG_REPRODUCED while the bug is present (something else once fixed).
  repro_command runs from the repo root. If a runnable repro is truly impossible, set static_only=true (such bugs are
  recorded but never posted automatically).
- Check it is not already reported: `gh search issues "<keywords>" --repo {repo}` (read only).
- Do NOT modify files outside _repros/, do not commit, push, comment or open anything.
- Already found before, skip: {known}
- Quality over quantity: at most {n} candidates; return an empty list if nothing is solid."""


def clone_fresh(repo):
    d = WORK / "repos" / repo.replace("/", "__")
    if d.exists():
        git("fetch", "-q", "--depth", "50", "origin", cwd=d)
        git("reset", "-q", "--hard", "FETCH_HEAD", cwd=d)
        git("clean", "-qfdx", "-e", "_repros", cwd=d)
    else:
        d.parent.mkdir(parents=True, exist_ok=True)
        import subprocess
        subprocess.run(["git", "clone", "-q", "--depth", "50", f"https://github.com/{repo}.git", str(d)], check=True)
    return d, git("rev-parse", "--short", "HEAD", cwd=d).stdout.strip()


def hunt(repo=None):
    c = cfg()
    if repo:
        from .discover import open_bug_issues, repo_check
        info, why = repo_check(repo)
        if not info:
            return log(f"not hunting {repo}: {why}")
        target = {"repo": repo, "focus": info.get("description") or "", "issues": open_bug_issues(repo)}
    else:
        target = next_target()
        if not target:
            return log("no project is due for a hunt")
    repo = target["repo"]
    clone, head = clone_fresh(repo)
    hist = load("history.json", {"count": 0, "seen": {}})
    known = [v["title"] for v in hist["seen"].values() if v.get("repo") == repo]
    n = c["limits"]["candidates_per_hunt"]
    issues = target.get("issues") or []
    start = ("These open bug reports have NO assignee and NO linked pull request. Prefer them; set issue_url to the report you "
             "reproduce (empty string for a bug you found yourself). Skip feature requests and reports already fixed:\n"
             + "\n".join(f"- #{x['number']} {x['title']} ({x['url']}): {x['body'][:400]}" for x in issues)) if issues else \
        "No open bug reports to start from: review the code yourself (issue_url = empty string)."
    log(f"hunting {repo} at {head}")
    res = agent("hunter", f"""You are doing a correctness review of the open-source project {repo} (this directory, commit {head}).
Look for functional defects real users hit: wrong results, crashes, hangs, lost data, bad defaults. Project: {target.get('focus', '')}
{start}
{RULES.format(repo=repo, known=json.dumps(known), n=n)}""", CAND, cwd=clone, timeout=c["limits"]["agent_timeout_seconds"] * 2) or {}
    found = []
    for cand in (res.get("candidates") or [])[:n]:
        key = f"{repo}#{cand['file']}:{cand['title'][:60]}"
        if key in hist["seen"]:
            continue
        steps, verdict = verify(repo, clone, head, cand)
        hist["seen"][key] = {"repo": repo, "title": cand["title"], "date": TODAY, "result": verdict.get("result", "rejected")}
        if verdict.get("result") == "confirmed":
            found.append(record(repo, head, cand, verdict, steps))
    save("history.json", hist)
    log(f"{repo}: {len(found)} verified bug(s)")
    return found


def verify(repo, clone, head, c):
    steps = []
    # 1. our own sandboxed run of the hunter's repro
    ok1, out1 = (None, "static evidence only") if c["static_only"] else run_repro(c["repro_command"], clone)
    steps.append({"step": "sandboxed repro run", "passed": ok1, "output": out1[-500:]})
    if ok1 is False:
        return steps, {"result": "repro-failed"}
    # 2. independent confirmation by a different agent, with its own repro
    ind = agent("checker", f"""Independent check. Another AI claims this bug exists in {repo} (this directory, commit {head}).
Claim: {c['title']}: {c['claim']}  (at {c['file']}:{c['line']}; when: {c['trigger']})
Be skeptical: look for guards, callers, tests or docs that make it a non-bug. Write your OWN minimal offline repro under
_repros/{c['id']}-check/ that prints BUG_REPRODUCED when present (no network, under 2 minutes; repro_command runs from the
repo root). Do not change other files.""", INDEP, cwd=clone) or {}
    ok2 = ind.get("verdict") == "confirmed"
    if ok2 and ind.get("repro_command"):
        ok2, out = run_repro(ind["repro_command"], clone)
        ind["reasoning"] = ind.get("reasoning", "") + f"\n[their repro: {'reproduced' if ok2 else 'did NOT reproduce'}] {out[-200:]}"
    elif ok2 and not c["static_only"]:
        ok2 = False                                   # a runnable bug must be reproduced by both sides
    steps.append({"step": "independent check", "passed": ok2, "output": ind.get("reasoning", "no answer")[-600:]})
    if not ok2:
        return steps, {"result": "independent-check-failed"}
    # 3. duplicate search
    dup = agent("fast", f"""Run these read-only searches and decide if this bug is already reported or being fixed upstream.
gh search issues "{c['title']}" --repo {repo} --limit 10
gh search prs "{c['title']}" --repo {repo} --limit 10
Try 2 shorter keyword variations too. Bug: {c['claim'][:400]}
""" + (f"It comes from the open report {c['issue_url']}, which is expected. duplicate=true only if somebody already fixes it: an open or "
       f"merged PR, an assignee, or a recent 'working on it' comment (gh issue view {c['issue_url']} --comments)." if c.get("issue_url")
       else "duplicate=true only if an existing issue or PR clearly describes the same bug."), DUP, cwd=clone) or {}
    steps.append({"step": "duplicate search", "passed": not dup.get("duplicate", False), "output": ", ".join(dup.get("links", [])) or "no matches"})
    if dup.get("duplicate"):
        return steps, {"result": "duplicate"}
    # 4. adversarial judge
    j = agent("judge", f"""Final adversarial review. Try hard to REFUTE this bug in {repo} (this directory, commit {head}).
Claim: {c['title']}: {c['claim']}  (at {c['file']}:{c['line']})
Evidence so far: {json.dumps(steps)[:3000]}
Is it intended, documented, unreachable, already fixed, or only theoretical? If it survives, explain what_breaks and the fix in
plain words, rate fix_size and acceptance (would maintainers want a PR?). fix_checked=true only if the evidence shows the
proposed fix works; otherwise false with one plain sentence in fix_unchecked_reason.""", JUDGE, cwd=clone) or {}
    ok4 = j.get("verdict") == "confirmed"
    steps.append({"step": "adversarial review", "passed": ok4, "output": j.get("why", "no answer")[:600]})
    return steps, ({**j, "result": "confirmed"} if ok4 else {"result": "refuted"})


def record(repo, head, c, j, steps):
    bugs = load_bugs()
    bid = f"{repo.split('/')[1]}-{c['id']}"
    b = {"id": bid, "repo": repo, "head": head, "title": c["title"], "file": c["file"], "line": c["line"],
         "repro_command": "" if c["static_only"] else c["repro_command"], "issue_url": c.get("issue_url", ""),
         "status": "found", "found": TODAY, "what_breaks": j["what_breaks"], "fix": j["fix"], "fix_size": j["fix_size"],
         "acceptance": j["acceptance"], "fix_checked": j["fix_checked"], "fix_unchecked_reason": j["fix_unchecked_reason"],
         "checks": [s["step"] for s in steps if s["passed"]], "evidence": steps}
    bugs.append(b)
    save_bugs(bugs)
    log(f"verified: {bid}: {c['title']}")
    return b
