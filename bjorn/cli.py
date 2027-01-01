"""bjorn <command>: discover | hunt [repo] | fix | send <id> | check | run | status | report"""
import argparse

from . import __version__
from .core import cfg, load_bugs, log


def run_once():
    """One full cycle: hunt a project, gate what was found, fix one approved bug, post what is ready, check outcomes."""
    from .fix import fix_next
    from .gate import gate_found
    from .hunt import hunt
    from .post import check_outcomes, post_ready
    from .report import weekly
    hunt()
    gate_found()
    fix_next()
    post_ready()
    check_outcomes()
    weekly()


def status():
    from collections import Counter
    bugs = load_bugs()
    for k, v in Counter(b["status"] for b in bugs).most_common():
        print(f"{v:4d}  {k}")
    for b in bugs:
        if b["status"] in ("ready", "held"):
            print(f"  [{b['status']}] {b['id']}: {b['title']}" + (f"  ({b.get('gate')})" if b["status"] == "held" else ""))


def main():
    ap = argparse.ArgumentParser(prog="bjorn", description=__doc__)
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("discover", help="find projects worth hunting")
    h = sub.add_parser("hunt", help="hunt one project (next in rotation, or the one named)")
    h.add_argument("repo", nargs="?")
    sub.add_parser("fix", help="gate new bugs, then write, test and review a fix for the best approved one")
    s = sub.add_parser("send", help="open the pull request for a ready fix (always within the posting limits)")
    s.add_argument("id")
    sub.add_parser("check", help="look for waiting reviewers, merges and closures (quick, no AI: schedule it every 30 minutes)")
    sub.add_parser("run", help="one full cycle (put this on a schedule)")
    sub.add_parser("status", help="what Bjorn has found and where each bug is")
    sub.add_parser("report", help="write this week's report now")
    a = ap.parse_args()
    cfg()
    if a.cmd == "discover":
        from .discover import discover
        discover(force=True)
    elif a.cmd == "hunt":
        from .gate import gate_found
        from .hunt import hunt
        hunt(a.repo)
        gate_found()
    elif a.cmd == "fix":
        from .fix import fix_next
        from .gate import gate_found
        gate_found()
        fix_next()
    elif a.cmd == "send":
        from .post import post_ready
        post_ready(force_id=a.id)
    elif a.cmd == "check":
        from .post import check_outcomes
        check_outcomes()
    elif a.cmd == "run":
        run_once()
    elif a.cmd == "status":
        status()
    elif a.cmd == "report":
        from .report import weekly
        weekly(force=True)
    log("done")


if __name__ == "__main__":
    main()
