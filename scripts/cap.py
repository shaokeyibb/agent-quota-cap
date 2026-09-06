#!/usr/bin/env python3
"""Turn a provider's remaining quota into a concurrency cap for sub-agents ("knives").

The cap answers one question for an orchestrator: *how many more long-running sub-agents can I
start right now without starving myself?* It is a pure function of the lowest remaining window,
a reserve the orchestrator keeps for its own work, the measured per-agent cost, and the
number of agents already running.

    cap  = clamp(floor((lowest_left_pct - reserve_pct) / cost_pct), 0, max)
    free = max(0, cap - alive)

Two extra thresholds drive the ``state`` field:

* ``low``      — lowest window below ``--low-pct`` (default 30): do not start new agents.
* ``critical`` — lowest window below ``--kill-pct`` (default 10): cancel running agents so the
  orchestrator itself keeps working (see ``quota_watch.py`` for the debounced daemon).

Per-agent cost is a calibration, not a constant. Defaults come from one day of operating a
game-UI test framework on 2026-09-06:

* Claude Code (Opus, 5-hour window): ~7.5 % of the window per agent-hour; the cap uses a
  planning horizon of ``min(hours_until_reset, 2)``, so ``cost_pct = 7.5 × horizon``.
* Codex CLI (Pro, 7-day window): ~25 mixed light/xhigh agents exhausted the week ⇒ ~4 % each.

Usage::

    python cap.py --provider claude [--alive N]
    python cap.py --provider codex  [--alive N] [--cost-pct 4] [--reserve-pct 10] [--max 8]
    python cap.py --from-json quota.json ...   # feed a saved *_quota.py --json payload

Output: one line ``cap=<n> free=<n> state=<ok|low|critical> lowest=<pct>% ...`` plus ``--json``.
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
DEFAULTS = {
    # provider: (cost_pct per agent [per hour for hourly windows], reserve_pct, max_cap, use_horizon)
    "claude": (7.5, 30.0, 10, True),
    "codex": (4.0, 10.0, 8, False),
}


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


def compute(quota: dict, *, cost_pct: float, reserve_pct: float, cap_max: int, alive: int, low_pct: float, kill_pct: float, use_horizon: bool) -> dict:
    windows = quota.get("windows") or []
    if not quota.get("ok") or not windows:
        return {"ok": False, "cap": 0, "free": 0, "state": "unavailable", "reason": quota.get("error", "no windows")}
    lowest = min(windows, key=lambda w: w["left_pct"])
    left = float(lowest["left_pct"])
    if quota.get("limit_reached"):
        left = min(left, 0.0)
    horizon = 1.0
    if use_horizon:
        hours = lowest.get("resets_in_h")
        horizon = min(float(hours), 2.0) if isinstance(hours, (int, float)) and hours > 0 else 2.0
        horizon = max(horizon, 0.25)
    effective_cost = cost_pct * horizon
    cap = int(math.floor((left - reserve_pct) / effective_cost)) if effective_cost > 0 else 0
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
        "cap": cap,
        "alive": alive,
        "free": max(0, cap - alive),
        "state": state,
        "lowest_window": lowest["name"],
        "lowest_left_pct": left,
        "windows": windows,
        "cost_pct": effective_cost,
        "reserve_pct": reserve_pct,
        "horizon_h": horizon if use_horizon else None,
    }


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=sorted(DEFAULTS), required=True)
    ap.add_argument("--from-json", help="use a saved <provider>_quota.py --json payload instead of fetching")
    ap.add_argument("--alive", type=int, default=0, help="sub-agents already running (counted by the caller)")
    ap.add_argument("--cost-pct", type=float, help="per-agent cost in %% of the window (per hour for claude)")
    ap.add_argument("--reserve-pct", type=float, help="%% of the window kept for the orchestrator itself")
    ap.add_argument("--max", type=int, dest="cap_max", help="hard upper bound on the cap")
    ap.add_argument("--low-pct", type=float, default=30.0)
    ap.add_argument("--kill-pct", type=float, default=10.0)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cost, reserve, cap_max, use_horizon = DEFAULTS[args.provider]
    result = compute(
        load_quota(args.provider, args.from_json),
        cost_pct=args.cost_pct if args.cost_pct is not None else cost,
        reserve_pct=args.reserve_pct if args.reserve_pct is not None else reserve,
        cap_max=args.cap_max if args.cap_max is not None else cap_max,
        alive=args.alive,
        low_pct=args.low_pct,
        kill_pct=args.kill_pct,
        use_horizon=use_horizon,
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
            f"cost={result['cost_pct']}% reserve={result['reserve_pct']}%{extra}"
        )
    return {"ok": 0, "low": 30, "critical": 10, "unavailable": 2}[result["state"]]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
