---
name: agent-quota-cap
description: Read the live subscription quota of Claude Code and Codex CLI (whatever rate-limit windows the plan reports — 5-hour, weekly, per-model extras), turn the lowest window into a safe concurrency cap for sub-agents, and watch it with a debounced LOW/CRITICAL daemon so the orchestrating session never starves itself.
---

# agent-quota-cap

Read the **real remaining quota** of the coding-agent subscriptions you orchestrate with, and
derive how many more sub-agents ("knives") you may start right now.

| Provider | Credential read (locally, never printed) | Endpoint | Windows reported |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` → `claudeAiOauth.accessToken` | `GET https://api.anthropic.com/api/oauth/usage` (status-line source) | 5-hour and 7-day |
| Codex CLI | `~/.codex/auth.json` → `tokens.access_token` / `account_id` | `GET https://chatgpt.com/backend-api/wham/usage` (TUI `/status` source) | Whatever the plan has: a primary window and an optional secondary one (Plus: 5-hour + weekly; a Pro account was observed with a single weekly window), plus per-model limits in `additional_rate_limits` |

The scripts do not assume a plan — they report every window the provider returns and the cap
follows the **lowest** one. All scripts are Python ≥ 3.10, standard library only, and print
**only percentages and reset times**. Run them on the machine where the credential lives (for a
remote build box, run them over ssh and parse the one-line JSON).

## When to use

- Before dispatching a batch of sub-agents (Claude `-p` sessions, `codex exec`, …): ask for the
  cap and never start more than `free`.
- During a long orchestration: run the watchdog so a shrinking window pauses new dispatches
  (LOW) and cancels running agents (CRITICAL) instead of letting the orchestrator itself hit
  the limit mid-task.
- When a provider aborts a sub-agent with "usage limit" — confirm it is a real exhaustion
  (`limit_reached` / a window at 0 %) rather than a parsing glitch.

## Instructions

1. **Read quota** (one line, or `--json` for the normalized shape
   `{ok, provider, plan?, limit_reached?, windows:[{name, used_pct, left_pct, resets_in_h, ...}], additional?}`):
   ```bash
   python scripts/claude_quota.py
   python scripts/codex_quota.py
   ```
2. **Derive the cap** (count agents you already run via `--alive N`):
   ```bash
   python scripts/cap.py --provider claude --alive 2
   python scripts/cap.py --provider codex  --alive 1
   # cap=<n> free=<n> state=ok|low|critical lowest=<window>:<pct>% model=hourly|flat ...   exit 0 / 30 / 10
   ```
   The cost model follows the length of the lowest window: windows up to 24 h are billed per
   agent-hour with a ≤ 2 h planning horizon (`--cost-hourly-pct`, default 7.5 %); weekly and
   longer windows are billed flat per agent (`--cost-flat-pct`, default 4 %). Dispatch rule:
   start new agents only while `free > 0` and `state == ok`. Pass the cap into your dispatcher
   as an environment variable (for example `CLAUDE_CAP` / `CODEX_CAP`) and let its preflight
   refuse when the alive count reaches it.
3. **Watch** in the background with debounce and hooks:
   ```bash
   python scripts/quota_watch.py --provider claude --interval 300 \
       --on-low "touch quota.low" --on-critical "bash cancel-subagents.sh"
   ```
   CRITICAL fires only after **two consecutive** polls below the kill line — providers have been
   seen returning one bogus sample right at a window rollover.
4. **Calibrate** for your workload (`--cost-hourly-pct`, `--cost-flat-pct`, `--reserve-pct`,
   `--max`); the defaults were measured on one day of running ~25 mixed agents.

## Interpretation rules

- `utilization` / `used_percent` from both providers are **0–100 percentages** (3.0 = 3 % used).
  Do not "fix" small values by multiplying by 100 — that reads a freshly reset window as 0 % left.
- The **lowest** window drives the cap, whichever it is on your plan (a 5-hour window during a
  burst, the weekly window after a heavy week).
- `state=low` means *stop starting* agents; `state=critical` means *cancel* them. The
  orchestrator's own session is the thing being protected.
- A window that is "0 % left" ten minutes after it was at 100 % is a parsing or provider
  glitch until a second poll agrees.

## Files

- `scripts/claude_quota.py` — Claude Code windows (5h / 7d).
- `scripts/codex_quota.py` — Codex CLI windows (primary / secondary as reported, plus per-model extras).
- `scripts/cap.py` — cap / free / state from the lowest window, with calibration flags.
- `scripts/quota_watch.py` — debounced daemon with LOW / CRITICAL hooks and a JSON state file.
