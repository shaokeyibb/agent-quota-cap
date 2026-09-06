#!/usr/bin/env python3
"""Claude Code subscription quota — read the 5-hour and 7-day windows.

Data source: the local Claude Code OAuth credential (``~/.claude/.credentials.json``,
``claudeAiOauth.accessToken``) and ``GET https://api.anthropic.com/api/oauth/usage`` — the
same endpoint the Claude Code status line uses. Nothing but percentages and reset times is
ever printed; the token never leaves this process.

Usage::

    python claude_quota.py            # one human-readable line
    python claude_quota.py --json     # normalized JSON (see ``normalize``)

Exit codes: 0 ok · 2 unavailable (no credential, network error, unexpected payload).

Field semantics (verified 2026-09-06): ``utilization`` is a **0–100 percentage** of the window
already used — 3.0 means 3 % used, *not* 300 % and *not* a 0–1 fraction. An earlier version of
this tool multiplied values ``<= 1.0`` by 100 and read a freshly reset window (1 % used) as
100 % used; do not reintroduce that heuristic.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

CREDENTIAL_PATH = os.path.join(os.path.expanduser("~"), ".claude", ".credentials.json")
USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
WINDOWS = (("5h", "five_hour"), ("7d", "seven_day"))


def _token() -> str | None:
    try:
        with open(CREDENTIAL_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    oauth = data.get("claudeAiOauth") or {}
    token = oauth.get("accessToken")
    return token if isinstance(token, str) and token else None


def fetch(token: str) -> dict:
    req = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "agent-quota-cap/claude_quota",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _hours_until(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        when = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    return round((when - datetime.now(timezone.utc)).total_seconds() / 3600, 2)


def normalize(raw: dict) -> dict:
    """Project the provider payload onto the shared shape consumed by ``cap.py``."""
    windows = []
    for name, key in WINDOWS:
        entry = raw.get(key)
        if not isinstance(entry, dict) or entry.get("utilization") is None:
            continue
        used = float(entry["utilization"])  # already a 0-100 percentage
        windows.append(
            {
                "name": name,
                "used_pct": round(used, 1),
                "left_pct": round(100.0 - used, 1),
                "resets_at": entry.get("resets_at"),
                "resets_in_h": _hours_until(entry.get("resets_at")),
            }
        )
    return {"ok": bool(windows), "provider": "claude", "windows": windows}


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    token = _token()
    if token is None:
        out = {"ok": False, "provider": "claude", "error": f"no OAuth credential at {CREDENTIAL_PATH}"}
        print(json.dumps(out) if as_json else out["error"])
        return 2
    try:
        raw = fetch(token)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out = {"ok": False, "provider": "claude", "error": type(exc).__name__}
        print(json.dumps(out) if as_json else f"claude usage unavailable: {out['error']}")
        return 2
    data = normalize(raw)
    if as_json:
        print(json.dumps(data, ensure_ascii=False))
        return 0 if data["ok"] else 2
    if not data["ok"]:
        print("claude usage unavailable: no windows in payload")
        return 2
    parts = [f"{w['name']}: {w['left_pct']}% left (resets in {w['resets_in_h']}h)" for w in data["windows"]]
    print("claude: " + " | ".join(parts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
