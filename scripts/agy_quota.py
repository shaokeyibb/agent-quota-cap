#!/usr/bin/env python3
"""Antigravity CLI (``agy``) quota — Gemini and third-party (Claude / GPT) 5-hour + weekly windows.

Data source: the local ``agy`` OAuth credential (``~/.gemini/antigravity-cli/antigravity-oauth-token``
→ ``token.access_token``) and the Cloud Code Assist private API that ``agy`` itself uses
(``POST <endpoint>/v1internal:loadCodeAssist`` for the plan and project, then
``POST <endpoint>/v1internal:retrieveUserQuotaSummary``). Only percentages and reset times are
printed; the token never leaves this process.

Usage::

    python agy_quota.py                          # one human-readable line, every group
    python agy_quota.py --json                   # normalized JSON (see ``normalize``)
    python agy_quota.py --model claude-sonnet-5-5-high    # only that model's group drives ``windows``
    AGY_QUOTA_MODEL=gemini-4-neon-high python agy_quota.py --json   # same, via environment

Exit codes: 0 ok · 2 unavailable.

Payload notes (verified against agy 1.5.20, Google AI Ultra account): the summary is
``groups[]``, each with a display name and ``buckets[]``. Every bucket has ``bucketId``,
``window`` (``5h`` / ``weekly``), ``remainingFraction`` (a **0–1 fraction of the window still
left**) and, once the window has started, ``resetTime`` (RFC 3339). A window nobody has touched
carries only ``remainingFraction: 1`` and no ``resetTime``. Bucket ids are ``gemini-5h`` /
``gemini-weekly`` for the Gemini models and ``3p-5h`` / ``3p-weekly`` for the third-party
models (Claude and GPT); all models inside a group share that group's two buckets, and usage is
billed proportionally to token cost. ``agy``'s own status line uses the same split: a model id
starting with ``gemini`` maps to the ``gemini-`` buckets, anything else to ``3p-``.

``--model`` / ``AGY_QUOTA_MODEL`` picks the group whose buckets fill ``windows`` (what ``cap.py``
follows); without it ``windows`` is every bucket, so the lowest of all groups governs. Buckets
marked ``disabled`` are not enforced and are skipped (as agy's status line does); a selected
group with no enforced bucket is reported ``unmetered``.

The request must carry ``User-Agent: antigravity/cli/<agy version>``. Checked against the live
server: an agent string without ``antigravity`` gets 403 "no valid license"; ``antigravity/cli``
without a recent version (1.0.0 tried) gets 200 but **the Gemini group is silently missing**. So
the script sends the version of the installed ``agy`` (``agy --version``), falling back to the
version this was verified with.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

TOKEN_PATH = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "antigravity-oauth-token")
# The endpoint is agy's ``--cloud_code_endpoint`` default; the override is for when agy changes it.
ENDPOINT = os.environ.get("AGY_CLOUD_CODE_ENDPOINT", "https://daily-cloudcode-pa.googleapis.com").rstrip("/")
VERIFIED_AGY_VERSION = "1.5.20"  # shortcut: used only when `agy --version` is unavailable; bump when re-verified
WINDOW_SECONDS = {"5h": 5 * 3600, "weekly": 7 * 86400}
REFRESH_MARGIN_S = 120


def _parse_ts(text: str | None) -> datetime | None:
    if not text:
        return None
    # Go's RFC 3339 has 1-9 fractional digits ("...37.637278721+08:00"); Python 3.10 wants 0, 3 or 6.
    text = re.sub(r"\.(\d+)", lambda m: "." + m.group(1)[:6].ljust(6, "0"), text.replace("Z", "+00:00"))
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _read_token() -> tuple[str, datetime | None] | None:
    try:
        with open(TOKEN_PATH, encoding="utf-8") as fh:
            tok = json.load(fh).get("token") or {}
    except (OSError, ValueError):
        return None
    access = tok.get("access_token")
    if not isinstance(access, str) or not access:
        return None
    return access, _parse_ts(tok.get("expiry"))


def _token(force: bool = False) -> str | None:
    """Access token, letting ``agy`` itself refresh it when it is (about to be) expired.

    Every ``agy`` start loads the credential file and renews an expired token (observed: the
    file was rewritten, expiry one hour out, a second after a start on a stale token), so one
    cheap ``agy models`` run is the refresh. We never hold the OAuth client secret ourselves.
    ``force`` refreshes regardless of the stored expiry (used after a 401).
    """
    cred = _read_token()
    if cred is None:
        return None
    if force or (cred[1] is not None and (cred[1] - datetime.now(timezone.utc)).total_seconds() < REFRESH_MARGIN_S):
        try:
            subprocess.run(["agy", "models"], capture_output=True, timeout=90, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        cred = _read_token()
        if cred is None or (cred[1] is not None and cred[1] <= datetime.now(timezone.utc)):
            return None
    return cred[0]


def _user_agent() -> str:
    version = VERIFIED_AGY_VERSION
    try:
        out = subprocess.run(["agy", "--version"], capture_output=True, text=True, timeout=30, check=False).stdout
        found = re.search(r"\d+(?:\.\d+)+", out)
        version = found.group(0) if found else version
    except (OSError, subprocess.TimeoutExpired):
        pass
    return f"antigravity/cli/{version} (agent-quota-cap)"


def _post(method: str, token: str, body: dict, user_agent: str) -> dict:
    req = urllib.request.Request(
        f"{ENDPOINT}/v1internal:{method}",
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": user_agent},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch(token: str) -> tuple[dict, dict]:
    """``(loadCodeAssist, retrieveUserQuotaSummary)`` — the project id comes from the first, as in agy."""
    agent = _user_agent()
    load = _post("loadCodeAssist", token, {"metadata": {"ideType": "ANTIGRAVITY"}}, agent)
    project = load.get("cloudaicompanionProject")
    summary = _post("retrieveUserQuotaSummary", token, {"project": project} if project else {}, agent)
    return load, summary


def _family(model: str) -> str:
    """Bucket-id prefix for a model id: ``gemini`` for Gemini models, ``3p`` for everything else."""
    return "gemini" if model.lower().startswith("gemini") else "3p"


def _window_s(label: str | None) -> float | None:
    if label in WINDOW_SECONDS:
        return float(WINDOW_SECONDS[label])
    m = re.fullmatch(r"(\d+)([hd])", label or "")
    return float(m.group(1)) * (3600 if m.group(2) == "h" else 86400) if m else None


def _bucket(entry: dict, group_name: str) -> dict | None:
    if entry.get("disabled") or entry.get("remainingFraction") is None:
        return None
    left = float(entry["remainingFraction"]) * 100  # remainingFraction is a 0-1 fraction
    reset = _parse_ts(entry.get("resetTime"))
    return {
        "name": entry.get("bucketId"),
        "group": group_name,
        "used_pct": round(100.0 - left, 1),
        "left_pct": round(left, 1),
        "window_s": _window_s(entry.get("window")),
        "resets_in_h": None if reset is None else round((reset - datetime.now(timezone.utc)).total_seconds() / 3600, 2),
        "resets_at": entry.get("resetTime"),
    }


def normalize(load: dict, summary: dict, model: str | None = None) -> dict:
    """Project the provider payload onto the shared shape consumed by ``cap.py``.

    ``groups`` lists every quota group (Gemini, third-party) with its enforced windows;
    ``windows`` is the selected model's group, or all of them when no model is given.
    """
    groups = []
    for grp in summary.get("groups") or []:
        entries = grp.get("buckets") or []
        name = grp.get("displayName") or ""
        family = str(entries[0].get("bucketId", "")).rsplit("-", 1)[0] if entries else ""
        groups.append({"name": name, "family": family, "windows": [w for w in (_bucket(b, name) for b in entries) if w]})
    plan = (load.get("paidTier") or load.get("currentTier") or {}).get("name")
    out = {"ok": bool(groups), "provider": "agy", "plan": plan, "model": model, "groups": groups}
    if not groups:
        return {**out, "error": "no quota groups in payload", "windows": []}
    if model:
        picked = [g for g in groups if g["family"] == _family(model)]
        if not picked:
            return {**out, "ok": False, "error": f"no quota group for model {model}", "windows": []}
        out["windows"] = picked[0]["windows"]
        if not out["windows"]:
            out["unmetered"] = True
    else:
        out["windows"] = [w for g in groups for w in g["windows"]]
    return out


def _line(data: dict) -> str:
    shown = [g for g in data["groups"] if not data["model"] or g["family"] == _family(data["model"])]
    parts = []
    for g in shown:
        wins = " | ".join(
            f"{w['name']}: {w['left_pct']}% left" + (f" (resets in {w['resets_in_h']}h)" if w["resets_in_h"] is not None else "")
            for w in g["windows"]
        )
        parts.append(f"{g['name']} [{wins or 'unmetered'}]")
    return f"agy({data['plan']}): " + "; ".join(parts)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--model", default=os.environ.get("AGY_QUOTA_MODEL") or None, help="agy model id (default: $AGY_QUOTA_MODEL)")
    args = ap.parse_args(argv)

    def fail(error: str) -> int:
        out = {"ok": False, "provider": "agy", "error": error}
        print(json.dumps(out) if args.json else f"agy usage unavailable: {error}")
        return 2

    token = _token()
    if token is None:
        return fail(f"no usable agy credential at {TOKEN_PATH} (log in with `agy`)")
    try:
        try:
            load, summary = fetch(token)
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                raise
            token = _token(force=True)  # rejected token: let agy renew it, then retry once
            if token is None:
                return fail("HTTP 401 and agy could not refresh its credential (log in with `agy`)")
            load, summary = fetch(token)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return fail(f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__)
    data = normalize(load, summary, args.model)
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
    elif data["ok"]:
        print(_line(data))
    else:
        print(f"agy usage unavailable: {data['error']}")
    return 0 if data["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
