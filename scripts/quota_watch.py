#!/usr/bin/env python3
"""Debounced quota watchdog: poll a provider, log, and fire hooks on LOW / CRITICAL.

Run it in the background next to an orchestrating agent session::

    python quota_watch.py --provider claude --interval 300 \
        --on-low  "touch /tmp/quota.low" \
        --on-critical "bash /path/to/cancel-all-subagents.sh"

Rules (mirroring how the cap is used):

* ``LOW`` — the lowest window drops below ``--low-pct`` (default 30 %): run ``--on-low`` once,
  then re-arm only after the window climbs back above ``low + 5``.
* ``CRITICAL`` — the lowest window drops below ``--kill-pct`` (default 10 %) on **two
  consecutive polls**: run ``--on-critical`` once (cancel sub-agents so the orchestrator itself
  keeps working), then re-arm above ``kill + 5``. The two-poll debounce exists because
  provider APIs have been observed returning a single wildly wrong sample right at a window
  rollover; one bad reading must not kill anything.
* Every poll appends one line to ``--log`` (``<ts> <provider> lowest=<pct> state=<...>``) and
  rewrites ``--state-file`` with the latest JSON, so other tools can read the cap without
  calling the provider again.

Only percentages are ever logged. Exit with Ctrl-C.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def poll(provider: str) -> dict:
    proc = subprocess.run([sys.executable, os.path.join(HERE, "cap.py"), "--provider", provider, "--json"], capture_output=True, text=True, check=False)
    line = (proc.stdout.strip().splitlines() or ["{}"])[-1]
    try:
        return json.loads(line)
    except ValueError:
        return {"ok": False, "state": "unavailable", "reason": line[-200:]}


def run_hook(cmd: str | None, log) -> None:
    if not cmd:
        return
    try:
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=600, check=False)
        log(f"hook exit={proc.returncode} {(proc.stdout or proc.stderr).strip()[-200:]}")
    except subprocess.TimeoutExpired:
        log("hook timeout")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", choices=("claude", "codex", "agy"), required=True)
    ap.add_argument("--interval", type=int, default=300, help="seconds between polls")
    ap.add_argument("--low-pct", type=float, default=30.0)
    ap.add_argument("--kill-pct", type=float, default=10.0)
    ap.add_argument("--on-low", help="shell command to run once when LOW is entered")
    ap.add_argument("--on-critical", help="shell command to run once when CRITICAL is confirmed")
    ap.add_argument("--log", default=os.path.join(HERE, "..", "quota_watch.log"))
    ap.add_argument("--state-file", default=os.path.join(HERE, "..", "quota_state.json"))
    args = ap.parse_args(argv)

    def log(msg: str) -> None:
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {args.provider} {msg}"
        print(line, flush=True)
        with open(args.log, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    low_armed = kill_armed = True
    crit_streak = 0
    log(f"watch start pid={os.getpid()} interval={args.interval}s low={args.low_pct} kill={args.kill_pct}")
    while True:
        result = poll(args.provider)
        with open(args.state_file, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False)
        if not result.get("ok"):
            log(f"unavailable: {result.get('reason')}")
            time.sleep(args.interval)
            continue
        lowest = float(result["lowest_left_pct"])
        log(f"lowest={result['lowest_window']}:{lowest}% cap={result['cap']} state={result['state']} lowArmed={low_armed} killArmed={kill_armed}")
        crit_streak = crit_streak + 1 if lowest < args.kill_pct else 0
        if lowest < args.kill_pct and kill_armed and crit_streak >= 2:
            log(f"CRITICAL <{args.kill_pct}% ({crit_streak} consecutive polls) -> on-critical")
            run_hook(args.on_critical, log)
            kill_armed = low_armed = False
        elif lowest < args.low_pct and low_armed:
            log(f"LOW <{args.low_pct}% -> on-low")
            run_hook(args.on_low, log)
            low_armed = False
        if lowest >= args.low_pct + 5:
            low_armed = True
        if lowest >= args.kill_pct + 5:
            kill_armed = True
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        raise SystemExit(130)
