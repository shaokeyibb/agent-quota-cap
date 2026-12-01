---
name: agent-quota-cap
description: Read the live subscription quota of Claude Code, Codex CLI and Antigravity CLI (agy) (whatever rate-limit windows the plan reports — 5-hour, weekly, per-model extras, Gemini vs Claude/GPT groups), turn the lowest window into a safe concurrency cap for sub-agents, and watch it with a debounced LOW/CRITICAL daemon so the orchestrating session never starves itself.
---

# agent-quota-cap

Read the **real remaining quota** of the coding-agent subscriptions you orchestrate with, and
derive how many more sub-agents ("knives") you may start right now.

| Provider | Credential read (locally, never printed) | Endpoint | Windows reported |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` → `claudeAiOauth.accessToken` | `GET https://api.anthropic.com/api/oauth/usage` (status-line source) | 5-hour and 7-day |
| Codex CLI | `~/.codex/auth.json` → `tokens.access_token` / `account_id` | `GET https://chatgpt.com/backend-api/wham/usage` (TUI `/status` source) | Whatever the plan has: a primary window and an optional secondary one (Plus: 5-hour + weekly; a Pro account was observed with a single weekly window), plus per-model limits in `additional_rate_limits` |
| Antigravity CLI (`agy`) | `~/.gemini/antigravity-cli/antigravity-oauth-token` → `token.access_token` | `POST https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary` (after `:loadCodeAssist` for the plan/project) — the Cloud Code Assist API agy itself calls | Two model groups, each with its own 5-hour and weekly bucket: **Gemini** (`gemini-5h`, `gemini-weekly`) and **third-party Claude / GPT** (`3p-5h`, `3p-weekly`) |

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
   `{ok, provider, plan?, limit_reached?, windows:[{name, used_pct, left_pct, resets_in_h, ...}], additional?}`;
   agy adds `groups:[{name, family, windows}]` and `unmetered?`):
   ```bash
   python scripts/claude_quota.py
   python scripts/codex_quota.py
   python scripts/agy_quota.py                              # Gemini and Claude/GPT groups
   python scripts/agy_quota.py --model claude-sonnet-5-5-high   # windows = that model's group only
   ```
2. **Derive the cap** (count agents you already run via `--alive N`):
   ```bash
   python scripts/cap.py --provider claude --alive 2
   python scripts/cap.py --provider codex  --alive 1
   AGY_QUOTA_MODEL=gemini-4-neon-high python scripts/cap.py --provider agy --alive 1
   # cap=<n> free=<n> state=ok|low|critical lowest=<window>:<pct>% model=hourly|flat ...   exit 0 / 30 / 10
   ```
   The cost model follows the length of the lowest window: windows up to 24 h are billed per
   agent-hour with a ≤ 2 h planning horizon (`--cost-hourly-pct`, default 7.5 %); weekly and
   longer windows are billed flat per agent (`--cost-flat-pct`, default 4 %). Dispatch rule:
   start new agents only while `free > 0` and `state == ok`. Pass the cap into your dispatcher
   as an environment variable (for example `CLAUDE_CAP` / `CODEX_CAP`) and let its preflight
   refuse when the alive count reaches it.
   For agy, say which model your sub-agents run (`AGY_QUOTA_MODEL=<agy model id>`, ids from
   `agy models`): a `gemini*` id follows the Gemini buckets, any other id (Claude, GPT) the
   third-party buckets. Without it the lowest of **all** buckets governs, which throttles Gemini
   agents when only the Claude/GPT group is low (and vice versa).
3. **Watch** in the background with debounce and hooks:
   ```bash
   python scripts/quota_watch.py --provider claude --interval 300 \
       --on-low "touch quota.low" --on-critical "bash cancel-subagents.sh"
   AGY_QUOTA_MODEL=claude-opus-5-5-high python scripts/quota_watch.py --provider agy ...
   ```
   CRITICAL fires only after **two consecutive** polls below the kill line — providers have been
   seen returning one bogus sample right at a window rollover.
4. **Calibrate** for your workload (`--cost-hourly-pct`, `--cost-flat-pct`, `--reserve-pct`,
   `--max`); the defaults were measured on one day of running ~25 mixed agents.

## Interpretation rules

- `utilization` / `used_percent` from both providers are **0–100 percentages** (3.0 = 3 % used).
  Do not "fix" small values by multiplying by 100 — that reads a freshly reset window as 0 % left.
- agy's `remainingFraction` is a **0–1 fraction of the window still left** (the opposite
  direction of the other two); the script already turns it into `left_pct` / `used_pct`.
- agy: all models in a group share that group's two buckets, and the API states that quota is
  consumed in proportion to token cost (costlier models drain a group faster). A window nobody
  has used has no `resetTime` (`resets_in_h: null`, 100 % left).
- agy: a request whose `User-Agent` is not `antigravity/cli/<recent version>` is refused (403) or,
  for an old version string, silently served **without the Gemini group**. The script sends the
  installed `agy --version`; if a Gemini model reports "no quota group", check that `agy` is on
  `PATH` and up to date. A missing group is an error, never "unlimited".
- agy: `unmetered` is only reported when the selected model's group exists but none of its buckets
  is enforced (`disabled`) — mirroring agy's own status line, which draws no bar for such a
  bucket. This case has not been observed on a live account.
- The **lowest** window drives the cap, whichever it is on your plan (a 5-hour window during a
  burst, the weekly window after a heavy week).
- `state=low` means *stop starting* agents; `state=critical` means *cancel* them. The
  orchestrator's own session is the thing being protected.
- A window that is "0 % left" ten minutes after it was at 100 % is a parsing or provider
  glitch until a second poll agrees.

## Files

- `scripts/claude_quota.py` — Claude Code windows (5h / 7d).
- `scripts/codex_quota.py` — Codex CLI windows (primary / secondary as reported, plus per-model extras).
- `scripts/agy_quota.py` — Antigravity CLI groups (Gemini / third-party), each with 5h + weekly buckets; `--model` / `AGY_QUOTA_MODEL` picks the group. When the access token is about to expire, or the API answers 401, it runs `agy models` once so `agy` renews its own credential file, then retries once; if that still fails it exits 2. No OAuth client secret is held here.
- `scripts/cap.py` — cap / free / state from the lowest window, with calibration flags.
- `scripts/quota_watch.py` — debounced daemon with LOW / CRITICAL hooks and a JSON state file.
