#!/usr/bin/env python3
"""First step of the setup, before `cvtailor` exists: `python3 scripts/bootstrap.py` (v2 V9).

Standard library only, and runs on old Pythons (macOS ships 3.9): it finds a Python that fits `requires-python`,
creates `.venv`, installs the package, checks `cvtailor --version` and the model command, then prints the next
command. Running it again only adds what is missing.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
VENV = REPO / ".venv"
EXECUTOR_COMMANDS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}
CANDIDATES = ("python3.14", "python3.13", "python3.12", "python3.11", "python3")


def min_python(pyproject_text):
    """(3, 11) from `requires-python = ">=3.11"`."""
    m = re.search(r'requires-python\s*=\s*"\s*>=\s*(\d+)\.(\d+)', pyproject_text)
    return (int(m.group(1)), int(m.group(2))) if m else (3, 11)


def python_version(exe):
    try:
        out = subprocess.run([exe, "-c", "import sys; print(sys.version_info[0], sys.version_info[1])"],
                             capture_output=True, text=True, timeout=20).stdout.split()
        return (int(out[0]), int(out[1]))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def find_python(minimum, which=shutil.which, version=python_version):
    """The newest Python on PATH that is at least `minimum`, as (path, version), or None."""
    found = []
    for name in CANDIDATES:
        path = which(name)
        v = version(path) if path else None
        if v and v >= minimum:
            found.append((v, path))
    return (max(found)[1], max(found)[0]) if found else None


def executor(config_text):
    """`ai.executor` from config.yaml, read without a YAML parser (not installed yet); default claude."""
    # shortcut: assumes the usual layout (`executor:` indented under `ai:`); doctor checks the real value later
    in_ai = False
    for line in config_text.splitlines():
        if re.match(r"^ai\s*:", line):
            in_ai = True
        elif re.match(r"^\S", line):
            in_ai = False
        elif in_ai:
            m = re.match(r"^\s+executor\s*:\s*['\"]?(\w+)", line)
            if m:
                return m.group(1)
    return "claude"


def starts(cvtailor):
    return cvtailor.exists() and subprocess.run([str(cvtailor), "--version"], capture_output=True).returncode == 0


def run(cmd):
    print("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, cwd=REPO).returncode == 0


def main():
    minimum = min_python((REPO / "pyproject.toml").read_text())
    want = ".".join(map(str, minimum))
    venv_python = VENV / "bin" / "python"
    cvtailor = VENV / "bin" / "cvtailor"

    if venv_python.exists() and (python_version(str(venv_python)) or (0, 0)) < minimum:
        print(f"fail: .venv uses Python older than {want}. Remove it (rm -rf .venv) and run this script again.")
        return 1
    if not venv_python.exists():
        found = find_python(minimum)
        if not found:
            print(f"fail: no Python {want} or newer on PATH. Install one, then run this script again:\n"
                  f"  macOS with Homebrew:  brew install python@3.13\n"
                  f"  pyenv:                pyenv install 3.13 && pyenv local 3.13\n"
                  f"  or the installer from https://www.python.org/downloads/")
            return 1
        path, v = found
        print(f"ok: Python {v[0]}.{v[1]} at {path}")
        if not run([path, "-m", "venv", str(VENV)]):
            print("fail: could not create .venv")
            return 1
    else:
        print("ok: .venv exists")

    if starts(cvtailor):
        print("ok: cvtailor is installed")
    else:
        if not run([str(venv_python), "-m", "pip", "install", "-q", "--disable-pip-version-check", "-e", ".[dev]"]):
            print("fail: pip install failed; read the error above (often no network or an old pip)")
            return 1
        if not starts(cvtailor):
            print("fail: cvtailor is installed but does not start")
            return 1
        print("ok: cvtailor installed")

    config = REPO / "config.yaml"
    name = executor(config.read_text() if config.exists() else "")
    command = EXECUTOR_COMMANDS.get(name)
    if command is None:
        print(f"note: ai.executor is {name!r}; doctor checks its command")
    elif not shutil.which(command):
        print(f"warn: `{command}` (ai.executor {name}) is not on PATH. Install it, or pick another "
              f"ai.executor in config.yaml: claude, codex, antigravity")
    else:
        try:
            ok = subprocess.run([command, "--version"], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        print(f"ok: `{command}` answers" if ok else f"warn: `{command} --version` failed; check that it works")

    print("\nNext: " + os.path.relpath(cvtailor, Path.cwd()) + " setup")
    return 0


if __name__ == "__main__":
    sys.exit(main())
