"""Fail a public desktop build before dependency installation if the checkout contains profile data."""
import re
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
# This repository contains only source files, lock lists and notices. No fixtures or binaries.
SUFFIXES = {".md", ".txt", ".lock", ".py", ".tsx", ".ts", ".css", ".json", ".yml"}
FORBIDDEN = re.compile(
    r"(?i)(?:^|/)(?:credentials?|secrets?|tokens?|cookies?|login[-_]?(?:state|data)|storage[-_]?state|"
    r"passwords?|google-client|client_secret[^/]*|backups?(?=/)|exports?(?=/)|\.env|profiles?|sessions?)(?:/|\.|$)"
)
SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    rb"|(?:gh[pousr]_|github_pat_|sk-(?:proj-)?|npm_)[a-zA-Z0-9_-]{26,}"
    rb"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|https?://[^\s/:@]{2,}:[^@\s/]+@"
    rb"|(?i:\b(?:password|client_secret|api[_-]?key|access[_-]?token|refresh[_-]?token|secret)"
    rb"['\x22]?\s*[:=]\s*['\x22][^'\x22\r\n]{8,}['\x22]|\bauthorization:\s*Bearer\s+\S{8,})"
)


def inspect(root, name):
    path = root / name
    if (path.suffix not in SUFFIXES and name not in {".gitignore", ".gitattributes", "scripts/ProjectTracker.spec",
                                                   "scripts/ProjectTrackerMax.spec", "scripts/WindowsSetup.cs"}) or FORBIDDEN.search(name):
        raise ValueError("Unexpected file in the release tree")
    if not path.is_file() or path.resolve(strict=True) != path or path.stat().st_nlink != 1:
        raise ValueError("Unexpected link in the release tree")
    data = path.read_bytes()
    if b"\x00" in data or data.startswith(b"SQLite format") or SECRET.search(data):
        raise ValueError("Review possible credential or binary file. Content withheld.")
    data.decode("utf-8")


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
    names = {name for name in tracked if name}
    if not names or subprocess.check_output(["git", "status", "--porcelain", "--ignored"], cwd=ROOT):
        raise ValueError("Expected a clean checkout before installing dependencies")
    for name in names:
        inspect(ROOT, name)
    print("Release source check:", len(names), "tracked text files, no profile files or credential patterns")


if __name__ == "__main__":
    main()
