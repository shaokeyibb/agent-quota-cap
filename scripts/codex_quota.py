#!/usr/bin/env python3
"""Codex CLI (ChatGPT subscription) quota — read the rate-limit windows.

Data source: the local Codex CLI OAuth credential (``~/.codex/auth.json`` →
``tokens.access_token`` + ``tokens.account_id``) and
``GET https://chatgpt.com/backend-api/wham/usage`` — the same endpoint the Codex TUI's
``/status`` screen reads. Only percentages and reset times are printed; the token never
leaves this process.

Usage::

    python codex_quota.py            # one human-readable line
    python codex_quota.py --json     # normalized JSON (see ``normalize``)

Exit codes: 0 ok · 2 unavailable.

Payload notes: ``rate_limit.primary_window`` / ``rate_limit.secondary_window`` are whatever the
plan defines — Plus reports a 5-hour primary plus a weekly secondary; a Pro account was observed
(2026-09-06) with a single 7-day primary (``limit_window_seconds`` = 604800) and a ``null``
secondary. The script names each window from its ``limit_window_seconds`` (``5h``, ``7d`` …)
instead of assuming a plan. Extra per-model limits live in ``additional_rate_limits[]`` (for
example a Spark model with its own 5-hour + 7-day windows). When a window is exhausted,
``codex exec`` aborts with ``You've hit your usage limit … try again at <reset time>`` and
``rate_limit.limit_reached`` turns true at the same moment.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

AUTH_PATH = os.path.join(os.path.expanduser("~"), ".codex", "auth.json")
USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"


def _credentials() -> tuple[str, str] | None:
    try:
        with open(AUTH_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    tokens = data.get("tokens") or {}
    token = tokens.get("access_token")
    if not isinstance(token, str) or not token:
        return None
    return token, str(tokens.get("account_id") or "")


def fetch(token: str, account_id: str) -> dict:
    req = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {token}",
            "ChatGPT-Account-ID": account_id,
            "User-Agent": "agent-quota-cap/codex_quota",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _window(name: str, entry: dict | None) -> dict | None:
    if not isinstance(entry, dict) or entry.get("used_percent") is None:
        return None
    used = float(entry["used_percent"])
    seconds = entry.get("limit_window_seconds")
    reset = entry.get("reset_after_seconds")
    label = name
    if isinstance(seconds, (int, float)):
        label = f"{int(seconds // 3600)}h" if seconds < 86400 else f"{int(seconds // 86400)}d"
    return {
        "name": label,
        "role": name,
        "used_pct": round(used, 1),
        "left_pct": round(100.0 - used, 1),
        "window_s": seconds,
        "resets_in_h": None if reset is None else round(float(reset) / 3600, 2),
        "resets_at": entry.get("reset_at"),
    }


def normalize(raw: dict) -> dict:
    """Project the provider payload onto the shared shape consumed by ``cap.py``."""
    rate = raw.get("rate_limit") or {}
    windows = [w for w in (_window("primary", rate.get("primary_window")), _window("secondary", rate.get("secondary_window"))) if w]
    extras = []
    for item in raw.get("additional_rate_limits") or []:
        sub = item.get("rate_limit") or {}
        subs = [w for w in (_window("primary", sub.get("primary_window")), _window("secondary", sub.get("secondary_window"))) if w]
        if subs:
            extras.append({"limit_name": item.get("limit_name"), "windows": subs})
    return {
        "ok": bool(windows),
        "provider": "codex",
        "plan": raw.get("plan_type"),
        "limit_reached": bool(rate.get("limit_reached")),
        "windows": windows,
        "additional": extras,
    }


def main(argv: list[str]) -> int:
    as_json = "--json" in argv
    creds = _credentials()
    if creds is None:
        out = {"ok": False, "provider": "codex", "error": f"no Codex credential at {AUTH_PATH}"}
        print(json.dumps(out) if as_json else out["error"])
        return 2
    try:
        raw = fetch(*creds)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        detail = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        out = {"ok": False, "provider": "codex", "error": detail}
        print(json.dumps(out) if as_json else f"codex usage unavailable: {detail}")
        return 2
    data = normalize(raw)
    if as_json:
        print(json.dumps(data, ensure_ascii=False))
        return 0 if data["ok"] else 2
    if not data["ok"]:
        print("codex usage unavailable: no rate_limit windows in payload")
        return 2
    parts = [f"{w['name']}: {w['left_pct']}% left (resets in {w['resets_in_h']}h)" for w in data["windows"]]
    flag = " LIMIT REACHED" if data["limit_reached"] else ""
    print(f"codex({data['plan']}): " + " | ".join(parts) + flag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
