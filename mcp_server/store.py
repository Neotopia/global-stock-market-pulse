"""User profile store behind an interface.

Default backend: a local JSON file, private/agent_profile.json (git-ignored).
The future backend is the private Neon schema in sql/private_profile.sql, which
is created only after the author's yes; it is not implemented here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from mcp_server import rules

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = ROOT / "private" / "agent_profile.json"
RISK_PROFILES = ("cautious", "balanced", "dynamic")

DEFAULT_PROFILE = {
    "mode": rules.DEFAULT_MODE,
    "language": "auto",
    "display": {"decimals": 2, "percent": True},
    "risk_profile": None,
}


class ProfileStore(Protocol):
    def get(self) -> dict: ...

    def save(self, profile: dict) -> dict: ...


def normalise(profile: dict | None) -> dict:
    """Merge onto the defaults and drop invalid values."""
    out = json.loads(json.dumps(DEFAULT_PROFILE))
    p = profile or {}
    if p.get("mode") in rules.MODES:
        out["mode"] = p["mode"]
    if isinstance(p.get("language"), str):
        out["language"] = p["language"]
    if isinstance(p.get("display"), dict):
        out["display"].update({k: v for k, v in p["display"].items() if k in out["display"]})
    if p.get("risk_profile") in RISK_PROFILES:
        out["risk_profile"] = p["risk_profile"]
    return out


class JsonProfileStore:
    def __init__(self, path: Path = DEFAULT_PATH) -> None:
        self.path = Path(path)

    def get(self) -> dict:
        try:
            return normalise(json.loads(self.path.read_text()))
        except (FileNotFoundError, json.JSONDecodeError):
            return normalise(None)

    def save(self, profile: dict) -> dict:
        clean = normalise(profile)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False))
        tmp.replace(self.path)
        return clean
