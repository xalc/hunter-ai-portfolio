from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def validate_manifest() -> None:
    path = ROOT / ".codex-plugin" / "plugin.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("name") != ROOT.name:
        fail("plugin name must match the repository directory")
    if data.get("skills") != "./skills/":
        fail("plugin must expose the top-level skills directory")


def validate_skills() -> None:
    for directory in sorted((ROOT / "skills").iterdir()):
        if not directory.is_dir():
            continue
        path = directory / "SKILL.md"
        text = path.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        if not match:
            fail(f"{path}: missing YAML frontmatter")
        metadata = yaml.safe_load(match.group(1))
        if metadata.get("name") != directory.name:
            fail(f"{path}: name must match directory")
        if not str(metadata.get("description") or "").strip():
            fail(f"{path}: description is required")
        if "[TODO:" in text:
            fail(f"{path}: unfinished scaffold placeholder")
        agent_file = directory / "agents" / "openai.yaml"
        if not agent_file.exists():
            fail(f"{directory}: agents/openai.yaml is required")
        interface = (yaml.safe_load(agent_file.read_text(encoding="utf-8")) or {}).get(
            "interface", {}
        )
        if not interface.get("display_name") or not interface.get("short_description"):
            fail(f"{agent_file}: incomplete interface metadata")


def scan_private_material() -> None:
    forbidden = {
        "private Tailscale hostname": re.compile(r"(?<!example)\.ts\.net", re.I),
        "host home path": re.compile(r"/home/[A-Za-z0-9._-]+/"),
        "private key": re.compile(r"BEGIN (?:RSA|OPENSSH) PRIVATE KEY"),
        "long bearer token": re.compile(r"Bearer [A-Za-z0-9._-]{20,}"),
    }
    suffixes = {".md", ".py", ".yaml", ".yml", ".json", ".toml", ".env", ".example"}
    ignored_parts = {".git", ".venv", ".pytest_cache", "__pycache__"}
    for path in ROOT.rglob("*"):
        if (
            not path.is_file()
            or ignored_parts.intersection(path.parts)
            or path.name == "uv.lock"
        ):
            continue
        if path.suffix not in suffixes and ".env." not in path.name:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in forbidden.items():
            if pattern.search(text):
                fail(f"{path.relative_to(ROOT)} contains {label}")


if __name__ == "__main__":
    validate_manifest()
    validate_skills()
    scan_private_material()
    print("repository validation passed")
