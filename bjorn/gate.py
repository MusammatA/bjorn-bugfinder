"""Release gate: finding a bug is not enough to fix and post it."""
import re

from .core import TODAY, agent, cfg, gh, git, load_bugs, log, run_repro, save_bugs, WORK

DUP = {"type": "object", "additionalProperties": False, "required": ["duplicate", "links"], "properties": {
    "duplicate": {"type": "boolean"}, "links": {"type": "array", "items": {"type": "string"}}}}


def release_gate(b):
    """'' if the bug may go on to be fixed, else why it is held. Needs all four verification checks with a runnable,
    sandbox-confirmed repro, and a fix maintainers are likely to want."""
    checks = " ".join(b.get("checks") or [])
    if not (b.get("repro_command") or "").strip() or "sandboxed repro run" not in checks:
        return "no runnable reproduction that we ran ourselves (static evidence only)"
    for need, why in (("independent check", "a second agent did not independently reproduce it"),
                      ("duplicate search", "the duplicate search did not pass"),
                      ("adversarial review", "the adversarial review did not clear it")):
        if need not in checks:
            return why
    if b.get("acceptance") == "low":
        return "maintainers are unlikely to want this fix"
    return ""


def gate_found():
    """Move every newly found bug to 'approved' (passes the gate) or 'held' (with the reason)."""
    bugs = load_bugs()
    for b in bugs:
        if b["status"] != "found":
            continue
        why = release_gate(b)
        b["status"], b["gate"] = ("held", why) if why else ("approved", "passed")
        log(f"{'held' if why else 'approved'} {b['id']}{': ' + why if why else ''}")
    save_bugs(bugs)


def pre_post_check(b, clone, default):
    """Last checks right before posting. '' if clear; 'covered upstream: ...' if someone else got there first;
    'no longer applies: ...' if the fix must be rewritten."""
    me = cfg()["github_user"]
    if (b.get("repro_command") or "").strip() and (clone / "_repros").exists():
        wt = WORK / "precheck" / b["id"]
        git("worktree", "remove", "--force", str(wt), cwd=clone, check=False)
        wt.parent.mkdir(parents=True, exist_ok=True)
        git("worktree", "add", "-q", "--detach", str(wt), f"origin/{default}", cwd=clone)
        try:
            import shutil
            shutil.copytree(clone / "_repros", wt / "_repros")
            still, _ = run_repro(b["repro_command"], wt)
        finally:
            git("worktree", "remove", "--force", str(wt), cwd=clone, check=False)
        if not still:
            return "covered upstream: the bug no longer reproduces on the project's latest code"
        fixed_still, _ = run_repro(b["repro_command"], clone)
        if fixed_still:
            return "no longer applies: after updating to the latest code the fix no longer stops the bug"
    m = re.search(r"/issues/(\d+)", b.get("issue_url") or "")
    if m:
        st = gh("issue", "view", m.group(1), "-R", b["repo"], "--json", "state,assignees", "--jq",
                '.state + " " + ([.assignees[].login] | join(","))').stdout.strip()
        if st.startswith("CLOSED"):
            return "covered upstream: the issue was closed"
        who = st.split(" ", 1)[-1].strip() if " " in st else ""
        if who and me not in who:
            return f"covered upstream: someone is assigned to the issue ({who})"
        prs = gh("search", "prs", f"#{m.group(1)}", "-R", b["repo"], "--state", "open", "--json", "url,author", "--jq",
                 f'[.[] | select(.author.login != "{me}") | .url] | join(" ")').stdout.strip()
        if prs:
            return f"covered upstream: another open pull request targets the issue: {prs[:200]}"
    t = re.sub(r"[^\w ]", " ", b["title"])[:80]
    prs = gh("search", "prs", t, "-R", b["repo"], "--state", "open", "--limit", "5", "--json", "title,url,author", "--jq",
             f'[.[] | select(.author.login != "{me}") | .title + " " + .url] | join("\\n")').stdout.strip()
    if prs and (agent("fast", f"""Bug about to be fixed in {b['repo']}: {b['title']}. Open pull requests found by a search:
{prs}
Does any of them clearly fix this same bug? duplicate=true only if so; links = those PR URLs.""", DUP) or {}).get("duplicate"):
        return "covered upstream: an open pull request by someone else already fixes this"
    return ""
