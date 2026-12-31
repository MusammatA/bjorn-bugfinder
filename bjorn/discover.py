"""Find projects worth hunting: active, licensed, popular enough, and not refusing AI-assisted contributions."""
import datetime as dt
import re
import subprocess

from .core import TODAY, cfg, gh, ghj, load, log, now, save

# Contribution rules that refuse AI-made work. Projects matching this are never hunted.
AI_BAN = re.compile(
    r"(?:do not|don't|won't|will not|never|no longer|cannot|can't)\s+(?:accept|merge|review|take|consider)[^.\n]{0,80}"
    r"(?:\bAI\b|\bLLM|ChatGPT|Copilot|generated|autonomous|agents?\b|bots?\b)"
    r"|(?:\bAI\b|LLM|machine)[- ]generated (?:code|contributions|pull requests|PRs)[^.\n]{0,40}(?:not|prohibited|banned|forbidden|rejected)"
    r"|autonomous (?:agents?|bots?)[^.\n]{0,60}(?:not allowed|prohibited|banned|forbidden)", re.I)
RULE_FILES = ("CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/CONTRIBUTING.md", "AGENTS.md",
              ".github/PULL_REQUEST_TEMPLATE.md", "CODE_OF_CONDUCT.md", "AI_POLICY.md", ".github/AI_POLICY.md")


def repo_check(repo):
    """(info, 'ok') if the project may be hunted, else (None, why)."""
    c = cfg()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        return None, "bad name"
    if repo in c["never_target"]:
        return None, "on your never_target list"
    i = ghj("api", f"repos/{repo}")
    if not i or i.get("archived") or i.get("disabled") or i.get("fork"):
        return None, "missing, archived or a fork"
    d = c["discovery"]
    if i.get("stargazers_count", 0) < d["min_stars"]:
        return None, "too small"
    if not i.get("license"):
        return None, "no licence"
    if i.get("language") not in c["languages"]:
        return None, f"language {i.get('language')}"
    pushed = dt.datetime.fromisoformat(i["pushed_at"].replace("Z", "+00:00"))
    if (dt.datetime.now(dt.timezone.utc) - pushed).days > d["max_idle_days"]:
        return None, "not maintained lately"
    for path in RULE_FILES:
        r = subprocess.run(["gh", "api", "-H", "Accept: application/vnd.github.raw", f"repos/{repo}/contents/{path}"],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and AI_BAN.search(r.stdout or ""):
            return None, f"{path} refuses AI-assisted contributions"
    return i, "ok"


def open_bug_issues(repo, n=12):
    """Open bug reports with no assignee and no linked pull request: the best starting points."""
    items = ghj("issue", "list", "-R", repo, "--state", "open", "--limit", "40", "--search",
                "no:assignee -linked:pr sort:updated-desc", "--json", "number,title,body,url,labels") or []
    bugish = [x for x in items if any(re.search(r"bug|crash|regression|error", l["name"], re.I) for l in x.get("labels", []))]
    return [{"number": x["number"], "title": x["title"], "url": x["url"], "body": (x.get("body") or "")[:600]}
            for x in (bugish or items)[:n]]


def discover(force=False):
    pool = load("targets.json", {"targets": {}, "skipped": {}, "last": 0})
    if not force and len(pool["targets"]) >= 10 and now() - pool["last"] < 86400:
        return pool
    c = cfg()
    since = (dt.date.today() - dt.timedelta(days=c["discovery"]["max_idle_days"])).isoformat()
    cands = {}
    for lang in c["languages"]:
        for flag in ("--help-wanted-issues", "--good-first-issues"):
            for it in ghj("search", "repos", "--language", lang.lower(), "--stars", f">={c['discovery']['min_stars']}", flag, ">=3",
                          "--updated", f">={since}", "--archived=false", "--sort", "updated", "--limit", "50", "--json", "fullName") or []:
                cands.setdefault(it["fullName"], f"active, open {flag[2:].replace('-', ' ')}")
    added = 0
    for repo, why in cands.items():
        if repo in pool["targets"] or repo in pool["skipped"]:
            continue
        info, reason = repo_check(repo)
        if not info:
            pool["skipped"][repo] = {"why": reason, "date": TODAY}
            continue
        pool["targets"][repo] = {"repo": repo, "why": why, "stars": info["stargazers_count"], "language": info["language"],
                                 "focus": (info.get("description") or "")[:200], "added": TODAY, "hunts": 0}
        added += 1
        if added >= c["discovery"]["max_new_per_round"]:
            break
    pool["last"] = now()
    save("targets.json", pool)
    log(f"discovery: {len(cands)} candidates, {added} new, pool {len(pool['targets'])}, skipped {len(pool['skipped'])}")
    return pool


def next_target():
    """Your own targets first in rotation, then discovered projects least-hunted first."""
    c = cfg()
    hist = load("history.json", {"count": 0, "seen": {}})
    k = hist["count"]
    hist["count"] = k + 1
    save("history.json", hist)
    own = c["targets"]
    if own and (k % 4 == 3 or not c["discovery"]["enabled"]):
        t = dict(own[(k // 4) % len(own)])
        info, why = repo_check(t["repo"])
        if info:
            return {**t, "issues": open_bug_issues(t["repo"])}
        log(f"skipping {t['repo']}: {why}")
    pool = discover()
    ts = [t for t in pool["targets"].values() if now() - t.get("last_hunt", 0) > 7 * 86400]
    if not ts:
        return None
    t = sorted(ts, key=lambda t: (t.get("hunts", 0), -t.get("stars", 0)))[0]
    t["last_hunt"], t["hunts"] = now(), t.get("hunts", 0) + 1
    save("targets.json", pool)
    return {**t, "issues": open_bug_issues(t["repo"])}
