"""Read and update the private .env file (KEY=value lines). The file itself is never committed."""
from __future__ import annotations

import os
from pathlib import Path

DEFAULT = Path(os.environ.get("LOCALAPPDATA", "")) / "ap-invoice-demo" / ".env"


def read(path: Path = DEFAULT) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def set_value(path: Path, key: str, value: str) -> None:
    path = Path(path)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    found = False
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            found = True
    if not found:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
