#!/usr/bin/env python3
"""
Fail the build if a credential has been committed.

Written after a near miss. While connecting Supabase in Version 5 the
database URL — which contains the password — was pasted into a terminal, a
chat message and very nearly a configuration file. Nothing was committed,
but nothing stopped it from being committed either, and a password in git
history survives deleting the line that held it.

What this looks for, and the reasoning behind each pattern:

  postgres://user:pass@host   A connection string with credentials inline.
                              This is the near miss above.
  AIza...                     A Google API key. The model key is the one
                              this project actually holds.
  xox[baprs]-...              A Slack token.
  ya29....                    A Google OAuth access token.
  sk-...                      An OpenAI-style key, in case a teammate
                              tries a different provider.
  NEXUS_API_KEYS=value        Our own API keys, with anything after the
                              equals sign.
  Fernet key assignment       The encryption key. Committing it would undo
                              the whole of the at-rest protection.

Deliberately simple. A dedicated scanner such as gitleaks or trufflehog
would do this better and look at history rather than only the working
tree; this exists because it needs no action to be installed, runs in
under a second, and catches the specific mistakes this project is placed
to make. It is a floor, not a replacement.

The placeholders used throughout the documentation — <password>,
YOUR-PASSWORD, your-key-here — are allowed, otherwise the README would
fail its own check.

Run directly, or let CI run it:
    python scripts/check_secrets.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Directories that are never scanned: dependencies, caches, the virtual
# environment and git's own object store.
SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build",
}

SKIP_SUFFIXES = {
    ".pyc", ".db", ".sqlite", ".sqlite3", ".png", ".jpg", ".jpeg",
    ".gif", ".pdf", ".zip", ".docx", ".xlsx", ".ico", ".woff", ".woff2",
}

# A match is a finding unless the matched text also matches one of the
# placeholder patterns below.
PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("PostgreSQL connection string with an inline password",
     re.compile(r"postgres(?:ql)?://[^\s:/@]+:[^\s@]+@[^\s/]+", re.I)),
    ("Google API key",
     re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
    ("Slack token",
     re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}")),
    ("Google OAuth access token",
     re.compile(r"\bya29\.[0-9A-Za-z_\-]{20,}")),
    ("OpenAI-style API key",
     re.compile(r"\bsk-[A-Za-z0-9]{32,}")),
    ("Nexus API keys assigned in a file",
     re.compile(r"NEXUS_API_KEYS\s*=\s*\S+")),
    ("Nexus encryption key assigned in a file",
     re.compile(r"NEXUS_ENCRYPTION_KEY\s*=\s*[A-Za-z0-9_\-]{30,}=*")),
]

# Text that looks like a credential but is documentation or a test value.
#
# FAKE is in this list because the encryption tests deliberately use a
# token of the right shape — a test that encrypted "abc" would not show
# that a real Google token is unreadable in the database. The word has to
# appear inside the value itself, not in a nearby comment, so marking
# something as fake is a visible choice in the string rather than
# something that can be done to a whole file by accident.
PLACEHOLDERS = re.compile(
    r"<[^>]*>"                      # <password>, <host>, <your-key>
    r"|YOUR[-_ ]?PASSWORD"
    r"|your[-_]?key[-_]?here"
    r"|\[YOUR-PASSWORD\]"
    r"|FAKE"
    r"|example|placeholder|changeme|xxx+|\.\.\."
    r"|key-for-|key-one|key-two|test-[a-z]+-key"
    r"|\$\{|\$\(|%s|\{\{",           # shell, CI and template substitution
    re.I,
)


def should_scan(path: Path) -> bool:
    if any(part in SKIP_DIRS for part in path.parts):
        return False
    return path.suffix.lower() not in SKIP_SUFFIXES


def scan_file(path: Path) -> list[tuple[int, str, str]]:
    """Return (line number, description, matched text) for each finding."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []

    findings: list[tuple[int, str, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for description, pattern in PATTERNS:
            for match in pattern.finditer(line):
                matched = match.group(0)
                if PLACEHOLDERS.search(matched):
                    continue
                # This file necessarily contains the patterns themselves.
                if path.name == "check_secrets.py":
                    continue
                findings.append((number, description, matched))
    return findings


def redact(text: str) -> str:
    """Show enough to locate the value without reprinting it in a log.

    A scanner that prints the secret it found copies that secret into the
    CI log, where it is visible to anyone who can read the build — which
    is the problem the scanner exists to prevent.
    """
    if len(text) <= 12:
        return text[:3] + "…"
    return f"{text[:8]}…{text[-4:]} ({len(text)} chars)"


def main() -> int:
    findings: list[str] = []

    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or not should_scan(path):
            continue
        for number, description, matched in scan_file(path):
            findings.append(
                f"  {path.relative_to(ROOT)}:{number}  {description}\n"
                f"      {redact(matched)}"
            )

    if findings:
        print("Possible credentials found in the working tree:\n")
        print("\n".join(findings))
        print(
            "\nRemove the value, replace it with an environment variable, and "
            "rotate the credential — deleting the line does not remove it "
            "from git history."
        )
        return 1

    print("No credentials found in the working tree.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
