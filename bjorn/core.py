"""Shared plumbing: config, state files, logging, the AI agent runner and the no-network sandbox."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOME = Path(os.environ.get("BJORN_HOME", Path.cwd()))
STATE, REPORTS, LOGS, WORK = (HOME / d for d in ("state", "reports", "logs", "work"))
TODAY = dt.date.today().isoformat()

DEFAULTS = {
    "github_user": "",
    "languages": ["Python", "JavaScript", "TypeScript"],
    "targets": [],
    "discovery": {"enabled": True, "min_stars": 150, "max_idle_days": 30, "max_new_per_round": 40},
    "limits": {"candidates_per_hunt": 3, "agent_timeout_seconds": 2700, "max_fix_lines": 400},
    "posting": {"auto_post": False, "max_open_prs_per_repo": 1, "max_prs_per_day": 2, "ai_disclosure": True},
    "never_target": [],
    "agents": {
        "hunter": {"command": ["claude", "-p", "--model", "opus", "--permission-mode", "acceptEdits", "--output-format", "json"]},
        "checker": {"command": ["claude", "-p", "--model", "sonnet", "--permission-mode", "acceptEdits", "--output-format", "json"]},
        "judge": {"command": ["claude", "-p", "--model", "opus", "--output-format", "json"]},
        "fast": {"command": ["claude", "-p", "--model", "haiku", "--output-format", "json"]},
        "coder": {"command": ["claude", "-p", "--model", "opus", "--permission-mode", "acceptEdits", "--output-format", "json"]},
    },
    "report": {"email": None},
}


def _merge(a, b):
    out = dict(a)
    for k, v in (b or {}).items():
        out[k] = _merge(a[k], v) if isinstance(v, dict) and isinstance(a.get(k), dict) else v
    return out


def load_config():
    p = HOME / "bjorn.json"
    if not p.exists():
        sys.exit(f"No bjorn.json in {HOME}. Copy bjorn.example.json to bjorn.json and fill in github_user.")
    cfg = _merge(DEFAULTS, json.loads(p.read_text()))
    if not cfg["github_user"]:
        sys.exit("Set github_user in bjorn.json (the account that forks and opens pull requests).")
    return cfg


CFG = None


def cfg():
    global CFG
    if CFG is None:
        CFG = load_config()
        for d in (STATE, REPORTS, LOGS, WORK):
            d.mkdir(parents=True, exist_ok=True)
    return CFG


def log(msg):
    line = f"[{dt.datetime.now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    with open(LOGS / f"bjorn-{TODAY}.log", "a") as f:
        f.write(line + "\n")


def load(name, default):
    p = STATE / name
    return json.loads(p.read_text()) if p.exists() else default


def save(name, data):
    STATE.mkdir(parents=True, exist_ok=True)
    p = STATE / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(p)


def load_bugs():
    return load("bugs.json", [])


def save_bugs(bugs):
    save("bugs.json", bugs)


def extract_json(text):
    """First JSON object in a model reply."""
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def agent(role, prompt, schema=None, cwd=None, timeout=None):
    """Run one step with the CLI agent configured for `role`. The prompt goes on stdin.
    With a schema, the reply must be a JSON object matching it (Claude Code: --json-schema)."""
    a = cfg()["agents"][role]
    cmd = list(a["command"])
    if schema:
        if "claude" in Path(cmd[0]).name:
            cmd += ["--json-schema", json.dumps(schema)]
        prompt += "\n\nReply with ONLY one JSON object matching this JSON Schema:\n" + json.dumps(schema)
    timeout = timeout or cfg()["limits"]["agent_timeout_seconds"]
    for attempt in (1, 2):
        log(f"  -> {role} ({' '.join(cmd[:3])}): {prompt.splitlines()[0][:70]}")
        try:
            p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd or HOME)
        except subprocess.TimeoutExpired:
            log(f"  !! {role} timed out")
            continue
        out = p.stdout.strip()
        try:
            env = json.loads(out)                      # claude --output-format json wraps the reply
        except json.JSONDecodeError:
            env = None
        if isinstance(env, dict):
            if schema and isinstance(env.get("structured_output"), dict):
                return env["structured_output"]
            out = env.get("result", out) if isinstance(env.get("result"), str) else out
        if not schema:
            return out
        data = extract_json(out)
        if data is not None:
            return data
        log(f"  !! {role} gave no usable JSON (attempt {attempt}): {(p.stderr or out)[-200:]}")
    return None


SANDBOX_MAC = """(version 1)
(allow default)
(deny network*)
(allow network* (local ip "localhost:*"))
(deny file-write*)
(allow file-write* (subpath "{work}") (subpath "/private/tmp") (subpath "/private/var/folders") (literal "/dev/null"))
"""


def sandboxed(cmd):
    """Wrap a shell command so it has no network and (on macOS) can only write inside work/."""
    if sys.platform == "darwin":
        prof = tempfile.NamedTemporaryFile("w", suffix=".sb", delete=False)
        prof.write(SANDBOX_MAC.format(work=str(WORK.resolve())))
        prof.close()
        return ["sandbox-exec", "-f", prof.name, "/bin/sh", "-c", cmd], prof.name
    if shutil.which("bwrap"):
        return ["bwrap", "--dev-bind", "/", "/", "--unshare-net", "--die-with-parent", "/bin/sh", "-c", cmd], None
    if shutil.which("unshare"):
        return ["unshare", "-rn", "/bin/sh", "-c", cmd], None
    sys.exit("No sandbox available (need macOS sandbox-exec, bubblewrap or unshare). Refusing to run untrusted repro code.")


def run_sandboxed(cmd, cwd, timeout=300):
    argv, prof = sandboxed(cmd)
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-2000:]
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout}s"
    finally:
        if prof:
            os.unlink(prof)


def run_repro(cmd, cwd):
    """A repro prints BUG_REPRODUCED while the bug exists."""
    if not (cmd or "").strip():
        return False, "no repro command"
    _, out = run_sandboxed(cmd, cwd)
    return "BUG_REPRODUCED" in out, out


def gh(*args):
    return subprocess.run(["gh", *args], capture_output=True, text=True)


def ghj(*args):
    p = gh(*args)
    try:
        return json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None
    except json.JSONDecodeError:
        return None


def git(*args, cwd, check=True):
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=check)


def now():
    return time.time()
