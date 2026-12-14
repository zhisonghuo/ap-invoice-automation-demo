"""Public-safety gate: run before every push to the public repo.

Scans every text file (and every file name) under --path for things that must never be
published: tenant user names, Dataverse/SharePoint hosts, function keys, secrets, private
keys, publisher contact details in a solution export, and the terms in a PRIVATE deny-list (client names, tenant-specific IDs) that lives
outside the repo. Exit code 0 = clean, 1 = hits (printed as file:line: rule).

Usage: python tools/check_public.py [--path .] [--denylist %LOCALAPPDATA%/ap-invoice-demo/denylist.txt]
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

SKIP_DIRS = {".git", ".superpowers", ".venv", "__pycache__", ".pytest_cache", "node_modules"}
IGNORE_MARKER = "public-check: ignore"  # for deliberate fake values in tests only
BINARY_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".mp4", ".ico", ".xlsx", ".docx"}

RULES: list[tuple[str, re.Pattern[str]]] = [
    ("tenant user name", re.compile(r"[\w.+-]+@[\w-]+\.onmicrosoft\.com", re.I)),
    ("dataverse url", re.compile(r"[\w-]+\.crm\d*\.dynamics\.com", re.I)),
    ("sharepoint host", re.compile(r"[\w-]+\.sharepoint\.com", re.I)),
    ("function key", re.compile(r"[?&]code=[A-Za-z0-9_\-]{20,}={0,2}")),
    ("function key header", re.compile(r"x-functions-key[\"':=\s]+[A-Za-z0-9_\-]{20,}", re.I)),
    ("api key header", re.compile(r"ocp-apim-subscription-key[\"':=\s]+[0-9a-f]{32}", re.I)),
    ("client id/secret", re.compile(r"client[_-]?(?:secret|id)[\"'\s]*[:=][\"'\s]*[A-Za-z0-9_\-.~]{16,}", re.I)),
    ("token", re.compile(r"(?:refresh|access)[_-]?token[\"'\s]*[:=][\"'\s]*[A-Za-z0-9_\-.]{20,}", re.I)),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("publisher contact detail", re.compile(r"<(City|County|Country|StateOrProvince|Line[123]|PostalCode|PostOfficeBox|Telephone[123]|Fax|Latitude|Longitude|PrimaryContactName|EMailAddress)(?:\s[^>]*)?>\s*[^<\s]", re.I)),
]

DEFAULT_DENYLIST = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "ap-invoice-demo" / "denylist.txt"


def load_denylist(path: Path) -> list[str]:
    if not path.exists():
        return []
    terms = []
    for line in path.read_text(encoding="utf-8").splitlines():
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(term.lower())
    return terms


def iter_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


def scan(root: Path, deny: list[str]) -> list[str]:
    hits: list[str] = []
    for file in iter_files(root):
        rel = file.relative_to(root).as_posix()
        for term in deny:
            if term in rel.lower():
                hits.append(f"{rel}: denylist term in file name")
        if file.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if IGNORE_MARKER in line:
                continue
            for rule, pattern in RULES:
                if pattern.search(line):
                    hits.append(f"{rel}:{lineno}: {rule}")
            low = line.lower()
            for term in deny:
                if term in low:
                    hits.append(f"{rel}:{lineno}: denylist term")
    return hits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--path", default=".", help="folder to scan (the public repo)")
    parser.add_argument("--denylist", default=str(DEFAULT_DENYLIST), help="private deny-list file")
    args = parser.parse_args(argv)

    hits = scan(Path(args.path).resolve(), load_denylist(Path(args.denylist)))
    for hit in hits:
        print(hit)
    print(f"{len(hits)} hit(s)" if hits else "clean")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
