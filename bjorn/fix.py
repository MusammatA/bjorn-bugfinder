"""Write, test and review a fix for an approved bug. Nothing here touches GitHub."""
import shutil
import subprocess

from .core import TODAY, WORK, agent, cfg, git, load_bugs, log, run_repro, run_sandboxed, save_bugs

FIX = {"type": "object", "additionalProperties": False, "required": ["done", "summary", "test_command", "pr_title", "pr_body", "notes"],
       "properties": {"done": {"type": "boolean"}, "summary": {"type": "string"}, "test_command": {"type": "string"},
                      "pr_title": {"type": "string"}, "pr_body": {"type": "string"}, "notes": {"type": "string"}}}
REVIEW = {"type": "object", "additionalProperties": False, "required": ["verdict", "problems", "unproven"], "properties": {
    "verdict": {"type": "string", "enum": ["ship", "revise", "reject"]}, "problems": {"type": "array", "items": {"type": "string"}},
    "unproven": {"type": "array", "items": {"type": "string"}}}}


def set_status(bid, **kw):
    bugs = load_bugs()
    for x in bugs:
        if x["id"] == bid:
            x.update(kw)
    save_bugs(bugs)


def fix(b):
    c = cfg()
    clone = WORK / "contrib" / b["id"]
    branch = f"fix/{b['id']}"
    if clone.exists():
        shutil.rmtree(clone)
    clone.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", "-q", "--depth", "50", f"https://github.com/{b['repo']}.git", str(clone)], check=True)
    git("checkout", "-q", "-b", branch, cwd=clone)
    src = WORK / "repos" / b["repo"].replace("/", "__") / "_repros"
    if src.exists():
        shutil.copytree(src, clone / "_repros")
    with open(clone / ".git" / "info" / "exclude", "a") as f:
        f.write("\n_repros/\n")
    set_status(b["id"], status="fixing")
    feedback = ""
    for rnd in (1, 2):
        out = agent("coder", f"""Write a pull-request-quality fix for a verified bug in {b['repo']} (this directory, branch {branch}).
Bug: {b['title']}  ({b['file']}:{b['line']})
What breaks: {b['what_breaks']}
Agreed fix: {b['fix']}
A reproduction runs from the repo root with `{b['repro_command']}` and prints BUG_REPRODUCED while the bug exists.
{('This fix has NOT been shown to work yet: ' + b.get('fix_unchecked_reason', '') + ' Your test must prove it.') if not b.get('fix_checked') else ''}
{('Reviewer feedback on your previous attempt, address all of it: ' + feedback) if feedback else ''}
1. Smallest correct change, in the project's style. No unrelated edits or reformatting.
2. Add or extend a regression test in the project's own suite that fails before and passes after.
3. Make the repro stop printing BUG_REPRODUCED. Do not edit the repro.
4. Do not commit or touch git config.
Return: done; summary (2 plain sentences); test_command (offline, under 5 minutes, only the relevant tests; empty if the project
cannot be tested offline); pr_title (under 70 chars); pr_body (markdown: what was wrong, how to reproduce, what changed, how it was
tested, and plainly anything NOT tested; concise and factual); notes.""", FIX, cwd=clone, timeout=3600)
        if not out or not out.get("done"):
            return set_status(b["id"], status="fix failed", error=(out or {}).get("notes", "no fix produced")[:500])
        still, rout = run_repro(b["repro_command"], clone)
        tests_ok, tout = True, "no offline test command"
        if out["test_command"].strip():
            code, tout = run_sandboxed(out["test_command"], clone, timeout=900)
            tests_ok = code == 0
        git("add", "-A", cwd=clone)
        diff = git("diff", "--cached", cwd=clone).stdout
        stat = git("diff", "--cached", "--numstat", cwd=clone).stdout.split("\n")
        lines = sum(int(a) + int(d) for a, d, *_ in (l.split("\t") for l in stat if l.strip()) if a.isdigit() and d.isdigit())
        problems = []
        if still:
            problems.append("the reproduction still prints BUG_REPRODUCED: " + rout[-300:])
        if not tests_ok:
            problems.append("the tests failed: " + tout[-500:])
        if not diff.strip():
            problems.append("no code changed")
        if lines > c["limits"]["max_fix_lines"]:
            problems.append(f"too big for a focused fix ({lines} lines)")
        if not b.get("fix_checked") and not out["test_command"].strip():
            problems.append("the fix was never shown to work and no offline test proves it; add one")
        if not problems:
            rev = agent("judge", f"""Review this pull request before it is sent to {b['repo']}. Be strict: maintainers must want to merge it.
Bug: {b['title']}. Agreed fix: {b['fix']}
Test output: {tout[-800:]}
Diff:
{diff[:30000]}
Check: correct and minimal, no unrelated changes, project style, meaningful regression test, no new risk.
verdict ship / revise (list problems) / reject. unproven: anything the fix relies on that the tests do not show.""", REVIEW, cwd=clone) or {}
            if rev.get("verdict") == "ship":
                git("-c", f"user.name={c['github_user']}", "-c", f"user.email={c['github_user']}@users.noreply.github.com",
                    "commit", "-q", "-m", out["pr_title"], "-m", out["summary"], cwd=clone)
                return set_status(b["id"], status="ready", fixed_on=TODAY,
                                  pr={"title": out["pr_title"], "body": out["pr_body"], "unproven": rev.get("unproven", [])})
            if rev.get("verdict") == "reject":
                return set_status(b["id"], status="fix failed", error="review rejected: " + "; ".join(rev.get("problems", [])))
            problems = rev.get("problems") or ["reviewer asked for changes"]
        feedback = "; ".join(problems)
        log(f"  round {rnd} needs work: {feedback[:200]}")
        git("reset", "-q", cwd=clone, check=False)
    set_status(b["id"], status="fix failed", error="still not right after two attempts: " + feedback[:400])


def fix_next():
    bugs = [b for b in load_bugs() if b["status"] == "approved"]
    rank = {"high": 0, "medium": 1, "low": 2}
    size = {"tiny": 0, "small": 1, "medium": 2, "large": 3}
    if not bugs:
        return log("no approved bug to fix")
    b = sorted(bugs, key=lambda b: (rank.get(b.get("acceptance"), 3), size.get(b.get("fix_size"), 4)))[0]
    log(f"fixing {b['id']}")
    fix(b)
