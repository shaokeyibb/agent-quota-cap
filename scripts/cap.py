#!/usr/bin/env python3
"""Turn a provider's remaining quota into a concurrency cap for sub-agents ("knives").

The cap answers one question for an orchestrator: *how many more long-running sub-agents can I
start right now without starving myself?* It is a pure function of the lowest remaining window,
a reserve the orchestrator keeps for its own work, the calibrated per-agent cost, and the
number of agents already running::

    cap  = clamp(floor((lowest_left_pct - reserve_pct) / cost_pct), 0, max)
    free = max(0, cap - alive)

The cost model follows the **length of the lowest window**, not the provider name, so it works
for any plan shape (Claude 5h + 7d; Codex Plus 5h + weekly; Codex Pro weekly-only; extra
per-model limits; anything a future plan reports):

* **Short window** (≤ ``--short-window-hours``, default 24 h): agents are billed per hour, so
  ``cost_pct = cost_hourly_pct × horizon`` with ``horizon = min(hours_until_reset, --horizon-hours)``
  — a window that resets in 30 minutes should not block dispatch for a 2-hour plan.
* **Long window** (weekly and up): a flat ``cost_flat_pct`` per agent.

Two thresholds drive ``state``:

* ``low``      — lowest window below ``--low-pct`` (default 30 %): do not start new agents.
* ``critical`` — lowest window below ``--kill-pct`` (default 10 %): cancel running agents so the
  orchestrator itself keeps working (``quota_watch.py`` debounces this over two polls).

Defaults are calibrations from one day of operating ~25 mixed agents (2026-09-06) — override them
for your workload: ``--cost-hourly-pct`` (default 7.5 % of a short window per agent-hour),
``--cost-flat-pct`` (default 4 % of a long window per agent), ``--reserve-pct`` (default 30 % for
short windows, 10 % for long ones), ``--max`` (default 8).

For ``--provider agy`` the windows come from the model group named by ``AGY_QUOTA_MODEL`` (an
``agy models`` id; unset = every group, lowest wins). A group with no enforced bucket is reported
``unmetered`` and gets the full ``--max``. The default costs were measured on Claude/Codex runs —
re-calibrate them for agy.

Usage::

    python cap.py --provider claude [--alive N]
    python cap.py --provider codex  [--alive N] [--cost-flat-pct 4] [--reserve-pct 10] [--max 8]
    AGY_QUOTA_MODEL=gemini-4-neon-high python cap.py --provider agy [--alive N]
    python cap.py --provider codex --from-json quota.json ...   # feed a saved *_quota.py --json payload

Output: one line ``cap=<n> free=<n> state=<ok|low|critical> lowest=<window>:<pct>% ...`` or ``--json``.
Exit code mirrors ``state``: 0 ok · 30 low · 10 critical · 2 unavailable.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROVIDERS = ("claude", "codex", "agy")


def load_quota(provider: str, from_json: str | None) -> dict:
    if from_json:
        with open(from_json, encoding="utf-8") as fh:
            return json.load(fh)
    script = os.path.join(HERE, f"{provider}_quota.py")
    proc = subprocess.run([sys.executable, script, "--json"], capture_output=True, text=True, check=False)
    line = (proc.stdout.strip().splitlines() or [""])[-1]
    try:
        return json.loads(line)
    except ValueError:
        return {"ok": False, "provider": provider, "error": proc.stdout.strip()[-200:] or proc.stderr.strip()[-200:]}


def _window_hours(window: dict) -> float | None:
    """Best-effort window length in hours (explicit ``window_s`` first, then the name like ``5h``/``7d``)."""
    seconds = window.get("window_s")
    if isinstance(seconds, (int, float)) and seconds > 0:
        return float(seconds) / 3600
    name = str(window.get("name", ""))
    try:
        if name.endswith("h"):
            return float(name[:-1])
        if name.endswith("d"):
            return float(name[:-1]) * 24
    except ValueError:
        pass
    return None


def compute(
    quota: dict,
    *,
    cost_hourly_pct: float,
    cost_flat_pct: float,
    reserve_pct: float | None,
    cap_max: int,
    alive: int,
    low_pct: float,
    kill_pct: float,
    horizon_hours: float,
    short_window_hours: float,
) -> dict:
    windows = quota.get("windows") or []
    if quota.get("ok") and quota.get("unmetered"):  # provider publishes no limit for this model
        return {"ok": True, "provider": quota.get("provider"), "plan": quota.get("plan"), "cap": cap_max,
                "alive": alive, "free": max(0, cap_max - alive), "state": "ok", "lowest_window": "unmetered",
                "lowest_left_pct": 100.0, "window_model": "unmetered", "cost_pct": 0.0, "reserve_pct": 0.0,
                "horizon_h": None, "windows": []}
    if not quota.get("ok") or not windows:
        return {"ok": False, "cap": 0, "free": 0, "state": "unavailable", "reason": quota.get("error", "no windows")}
    lowest = min(windows, key=lambda w: w["left_pct"])
    left = float(lowest["left_pct"])
    if quota.get("limit_reached"):
        left = min(left, 0.0)
    length_h = _window_hours(lowest)
    short = length_h is not None and length_h <= short_window_hours
    if short:
        hours = lowest.get("resets_in_h")
        horizon = min(float(hours), horizon_hours) if isinstance(hours, (int, float)) and hours > 0 else horizon_hours
        horizon = max(horizon, 0.25)
        cost = cost_hourly_pct * horizon
        reserve = 30.0 if reserve_pct is None else reserve_pct
    else:
        horizon = None
        cost = cost_flat_pct
        reserve = 10.0 if reserve_pct is None else reserve_pct
    cap = int(math.floor((left - reserve) / cost)) if cost > 0 else 0
    cap = max(0, min(cap, cap_max))
    if left < kill_pct:
        state = "critical"
    elif left < low_pct:
        state, cap = "low", 0
    else:
        state = "ok"
    return {
        "ok": True,
        "provider": quota.get("provider"),
        "plan": quota.get("plan"),
        "cap": cap,
        "alive": alive,
        "free": max(0, cap - alive),
        "state": state,
        "lowest_window": lowest["name"],
        "lowest_left_pct": left,
        "window_model": "hourly" if short else "flat",
        "cost_pct": round(cost, 3),
        "reserve_pct": reserve,
        "horizon_h": horizon,
        "windows": windows,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=PROVIDERS, required=True)
    ap.add_argument("--from-json", help="use a saved <provider>_quota.py --json payload instead of fetching")
    ap.add_argument("--alive", type=int, default=0, help="sub-agents already running (counted by the caller)")
    ap.add_argument("--cost-hourly-pct", type=float, default=7.5, help="%% of a short window one agent spends per hour")
    ap.add_argument("--cost-flat-pct", type=float, default=4.0, help="%% of a long (weekly+) window one agent spends in total")
    ap.add_argument("--reserve-pct", type=float, help="%% kept for the orchestrator (default 30 short / 10 long)")
    ap.add_argument("--max", type=int, dest="cap_max", default=8, help="hard upper bound on the cap")
    ap.add_argument("--horizon-hours", type=float, default=2.0, help="planning horizon for short windows")
    ap.add_argument("--short-window-hours", type=float, default=24.0, help="windows up to this length use the hourly model")
    ap.add_argument("--low-pct", type=float, default=30.0)
    ap.add_argument("--kill-pct", type=float, default=10.0)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    result = compute(
        load_quota(args.provider, args.from_json),
        cost_hourly_pct=args.cost_hourly_pct,
        cost_flat_pct=args.cost_flat_pct,
        reserve_pct=args.reserve_pct,
        cap_max=args.cap_max,
        alive=args.alive,
        low_pct=args.low_pct,
        kill_pct=args.kill_pct,
        horizon_hours=args.horizon_hours,
        short_window_hours=args.short_window_hours,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif not result["ok"]:
        print(f"cap=0 state=unavailable reason={result['reason']}")
    else:
        extra = f" horizon={result['horizon_h']}h" if result["horizon_h"] is not None else ""
        print(
            f"cap={result['cap']} free={result['free']} state={result['state']} "
            f"lowest={result['lowest_window']}:{result['lowest_left_pct']}% alive={result['alive']} "
            f"model={result['window_model']} cost={result['cost_pct']}% reserve={result['reserve_pct']}%{extra}"
        )
    return {"ok": 0, "low": 30, "critical": 10, "unavailable": 2}[result["state"]]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
