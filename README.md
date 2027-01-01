# Bjorn bug finder

Bjorn finds real bugs in open-source projects, proves them, fixes them, and sends pull requests that maintainers want to merge.

Bjorn assumes it is wrong until it can prove otherwise. Every bug has to survive four independent checks before it is recorded, a release gate before anyone writes a fix, a test-and-review loop before the fix counts as done, and a last re-check right before anything reaches GitHub.

```
discover ─▶ hunt ─▶ verify (4 checks) ─▶ release gate ─▶ fix + test + review ─▶ pre-post check ─▶ pull request
                                                                                                       │
                          weekly report ◀── merged / closed ◀ ─────────────────────────────────────────┤
                          urgent alert  ◀── reviewer waiting ◀ ────────────────────────────────────────┘
```

## How a bug earns a pull request

**1. Discover.** GitHub search finds active, licensed projects (at least 150 stars, pushed in the last 30 days, in your languages) that have open `help wanted` or `good first issue` reports. A project is skipped if its CONTRIBUTING, AGENTS, AI_POLICY or code of conduct refuses AI-assisted contributions, and it is checked again right before posting.

**2. Hunt.** A strong coding agent starts from open bug reports that have no assignee and no linked pull request. Each bug it reports needs a minimal offline reproduction that prints `BUG_REPRODUCED`.

**3. Verify.** All four checks must pass:

| Check | What it rules out |
|---|---|
| Bjorn runs the hunter's reproduction itself, in a no-network sandbox | claims that don't reproduce |
| A *different* agent confirms the bug independently, with its own reproduction | one model's confirmation bias |
| A duplicate search of the project's issues and pull requests | work someone already did |
| A judge agent tries hard to refute the bug (intended? documented? unreachable? already fixed?) | real behaviour that isn't a bug |

**4. Release gate.** A verified bug is held back if it has no runnable reproduction (static evidence only), if any check is missing, or if maintainers are unlikely to want the fix.

**5. Fix.** The coding agent writes the smallest fix plus a regression test. Bjorn then runs the reproduction (it must stop printing `BUG_REPRODUCED`) and the project's tests, both sandboxed, and a judge reviews the diff. A fix is sent back for revision if:
- it is larger than 400 lines
- it relies on something no test proves
- the review isn't a clean "ship"

There are two rounds at most, then Bjorn gives up.

**6. Pre-post check.** Right before posting, Bjorn makes sure the bug still deserves a pull request. It stops if:
- the bug no longer reproduces on the project's latest code
- the fix no longer stops it after rebasing
- the issue was closed or assigned to someone else
- someone else already opened a pull request for it

**7. Post, politely.** Pull requests go out under these defaults:
- at most one open pull request per project and two a day
- every pull request says that AI helped, explains how the fix was verified, and lists anything the tests don't cover

`auto_post` is **off by default**: Bjorn prepares the fix, and you run `bjorn send <id>` after reading it.

## Quiet by default

Bjorn writes one weekly report to `reports/`, which you can also have emailed: accepted contributions first, then the fixes it sent and the numbers. Everything else waits for that report, except emergencies.

## Emergencies are reported right away

An emergency is anything where a person is waiting for you:
- a reviewer (not a bot) commented, asked a question or requested changes, and nobody has answered since
- someone objects to a pull request, calls it spam, or mentions a ban

Alerts go to `reports/URGENT.md` and, if configured, email. Each comment is reported once, and a failed email is tried again on the next check. Silence makes reviewers give up on good fixes, so run `bjorn check` every 30 minutes. It is quick and uses no AI:

```
*/30 * * * * cd ~/bjorn && bjorn check
```

Bjorn tells you what the reviewer said. Answering is up to you.

## Install

You need Python 3.10+, `git`, an authenticated [GitHub CLI](https://cli.github.com/) (`gh auth login`), and a command-line coding agent. The default config uses [Claude Code](https://claude.com/claude-code) (`claude -p`). Any agent CLI that reads a prompt on stdin and can edit files in its working directory will work; set it per role in `agents`.

```sh
git clone https://github.com/MusammatA/bjorn-bugfinder
cd bjorn-bugfinder
pip install -e .
mkdir ~/bjorn && cd ~/bjorn          # Bjorn keeps its state, reports and clones here
cp /path/to/bjorn-bugfinder/bjorn.example.json bjorn.json
# edit bjorn.json: set github_user, and optionally your own targets
```

The sandbox is `sandbox-exec` on macOS (no network; writes only inside `work/`), or bubblewrap / `unshare` on Linux (no network). Bjorn refuses to run reproduction code when no sandbox is available.

## Use

```sh
bjorn hunt owner/project   # hunt one project, verify, gate
bjorn hunt                 # hunt the next project in rotation
bjorn fix                  # fix the best approved bug (write, test, review)
bjorn status               # what was found, what's ready, what was held and why
bjorn send <id>            # open the pull request for a ready fix
bjorn check                # any reviewer waiting? anything merged or closed? (quick, no AI)
bjorn run                  # one full cycle; put this on a schedule (cron, launchd)
bjorn report               # write this week's report now
```

To send email, set `report.email` in `bjorn.json` and `SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD` (and optionally `SMTP_PORT`) in the environment. Keep passwords out of `bjorn.json`.

## Configuration

| Key | Default | Meaning |
|---|---|---|
| `github_user` | (required) | account that forks and opens pull requests |
| `languages` | Python, JavaScript, TypeScript | projects to hunt; you need to be able to run their tests offline |
| `targets` | `[]` | your own projects, hunted every 4th round |
| `never_target` | `[]` | projects Bjorn must never touch |
| `posting.auto_post` | `false` | send ready fixes without `bjorn send` |
| `posting.max_open_prs_per_repo` | `1` | never more open pull requests than this in one project |
| `posting.max_prs_per_day` | `2` | overall daily cap |
| `posting.ai_disclosure` | `true` | add the AI-assistance note to every pull request |
| `agents.<role>.command` | Claude Code | CLI for `hunter`, `checker`, `judge`, `fast`, `coder` |

Make `checker` a different model from `hunter`, so the independent check doesn't share the hunter's blind spots.

## Be a good guest

Maintainers owe you nothing, and an unwanted pull request costs them time. Keep the limits low, read your fixes before turning on `auto_post`, answer review comments yourself, and close a pull request when a maintainer says no. If a project asks contributors not to use AI tools, Bjorn skips it; please don't work around that.

## Where it came from

Bjorn started as a personal agent that hunted bugs in the tools its author uses every day. It found 91 bugs and opened 65 pull requests before being generalized into this tool.

## License

MIT
