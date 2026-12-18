#!/usr/bin/env python3
"""PreToolUse(Bash) hook: run the /verify checks before Claude commits code changes.

- Ignores any Bash command that doesn't run `git commit`.
- Skips the checks when no code paths have uncommitted changes (docs-only commits).
- Otherwise runs pytest, `mockpay-openapi --check`, and the verify smoke test.
  On failure it exits 2, which blocks the commit and feeds the reason back to Claude.

Pipe-test:  echo '{"tool_input":{"command":"git commit -m x"}}' | python3 .claude/hooks/verify-before-commit.py
"""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
CODE_PATHS = ("app/", "tests/", "pyproject.toml", ".claude/skills/verify/")
VENV = ROOT / ".venv" / "bin"
CHECKS = [
    ("pytest", [str(VENV / "pytest"), "-q"]),
    ("openapi spec", [str(VENV / "mockpay-openapi"), "--check"]),
    ("smoke test", [str(VENV / "python"), ".claude/skills/verify/smoke.py"]),
]
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}


def runs_git_commit(command: str) -> bool:
    # Only the first line of each heredoc'd command matters; split on shell operators.
    for segment in re.split(r"&&|\|\||[;|\n]", command):
        try:
            tokens = shlex.split(segment)
        except ValueError:  # unbalanced quotes, e.g. a multi-line -m message
            tokens = segment.split()
        while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):  # FOO=bar git commit
            tokens = tokens[1:]
        if not tokens or Path(tokens[0]).name != "git":
            continue
        rest = tokens[1:]
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            i += 2 if rest[i] in GIT_OPTS_WITH_ARG else 1
        if i < len(rest) and rest[i] == "commit":
            return True
    return False


def changed_code_files() -> list[str]:
    # Staged, unstaged, and untracked: the commit may be preceded by `git add -A` in the same command.
    out = subprocess.run(
        ["git", "status", "--porcelain", "--untracked-files=all"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    paths = [line[3:].split(" -> ")[-1].strip('"') for line in out.splitlines() if line.strip()]
    return [p for p in paths if p.startswith(CODE_PATHS)]


def block(reason: str) -> None:
    print(reason, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
    except json.JSONDecodeError:
        return
    if not runs_git_commit(command):
        return
    files = changed_code_files()
    if not files:
        return
    if not (VENV / "python").exists():
        block("verify-before-commit: .venv is missing. Run `python3 -m venv .venv && "
              ".venv/bin/pip install -e \".[dev]\"`, then commit again.")

    failures = []
    for name, cmd in CHECKS:
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if r.returncode != 0:
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-25:])
            failures.append(f"--- {name} FAILED ({' '.join(cmd[1:]) or cmd[0]}) ---\n{tail}")

    if failures:
        block("Commit blocked by verify-before-commit hook: code changes failed verification.\n"
              "Fix the failures (or report them to the user), then commit again.\n\n" + "\n\n".join(failures))
    print(json.dumps({"systemMessage": f"verify-before-commit: all checks passed ({len(files)} code files changed)"}))


if __name__ == "__main__":
    main()
