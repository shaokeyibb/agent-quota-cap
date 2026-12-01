# agent-quota-cap

English · [简体中文](README.zh-CN.md)

An [agent skill](https://skills.sh/) that lets your coding agent **know its own subscription
quota** — Claude Code, Codex CLI and Antigravity CLI (`agy`) — and use it: before it fans out sub-agents, it computes how
many it can safely start; while a long job runs, it can watch the windows and pause or cancel
sub-agents before the orchestrating session starves itself.

Works with whatever rate-limit windows your plan has (5-hour, weekly, per-model extras); the
agent always follows the lowest one.

## Install

```bash
npx skills add shaokeyibb/agent-quota-cap -g     # user scope, all projects
npx skills add shaokeyibb/agent-quota-cap        # this project only
```

Requires Python ≥ 3.10 on the machine where the agent runs, and a logged-in Claude Code and/or
Codex CLI and/or Antigravity CLI (`agy`) on the machine whose quota you care about.

## What you can ask your agent

Once installed, the agent reads `SKILL.md` and knows how to do these on request:

- "How much Claude / Codex / Antigravity quota do I have left right now?"
- "How much Gemini quota and how much Claude-via-agy quota is left?"
- "How many more sub-agents can you start without running me dry? Use that as the cap."
- "Watch the quota while you work; stop dispatching below 30 % and cancel running sub-agents
  below 10 %."
- "That sub-agent died with *usage limit* — was the window really exhausted?"

Typical answers look like `claude: 5h: 87% left (resets in 1.5h) | 7d: 97% left` and
`cap=4 free=2 state=ok lowest=5h:87%`.

## What it reads, and what it never does

| Provider | Credential it reads (locally) | Endpoint it calls | Windows |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` | `api.anthropic.com/api/oauth/usage` — the same source as the Claude Code status line | 5-hour and 7-day |
| Codex CLI | `~/.codex/auth.json` | `chatgpt.com/backend-api/wham/usage` — the same source as the Codex TUI `/status` screen | primary + optional secondary window as your plan defines them (e.g. Plus: 5-hour + weekly), plus per-model extras |
| Antigravity CLI (`agy`) | `~/.gemini/antigravity-cli/antigravity-oauth-token` | `daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary` — the Cloud Code Assist API `agy` itself calls | two model groups, each with a 5-hour and a weekly bucket: **Gemini** and **third-party (Claude / GPT)** |

For `agy`, tell the agent which model your sub-agents use (`AGY_QUOTA_MODEL=claude-sonnet-5-5-high`,
ids from `agy models`) so the cap follows that model's group — `gemini*` ids use the Gemini
buckets, everything else the third-party buckets; without it the lowest of all buckets governs.
When the access token is about to expire (or the API answers 401), the script runs `agy models`
once so `agy` renews its own credential, then retries once — no OAuth client secret is stored here. The endpoint is private and
undocumented; it needs a `User-Agent` of the form `antigravity/cli/<version>` (the installed
`agy --version` is sent) and the script will break if Google changes it.

Tokens never leave the process and are never printed or logged; the agent only ever sees
percentages and reset times. No third-party service is involved. Everything is standard-library
Python.

## Calibration

The cap is `floor((lowest_window_left − reserve) / cost_per_agent)`, capped by a maximum. The
per-agent cost defaults came from one day of running ~25 mixed sub-agents; they are starting
points, not truths. Tell your agent to adjust them if its estimates run hot or cold — the
knobs are documented in `SKILL.md` (`--cost-hourly-pct` for short windows, `--cost-flat-pct` for
weekly ones, `--reserve-pct`, `--max`).

## Field notes

- Whichever window is lowest drives the cap: a 5-hour window during a burst, the weekly window
  after a heavy week. On a plan with only a weekly window, one busy day can spend the whole
  week.
- The watchdog needs **two consecutive** readings below the kill line before it cancels
  anything — providers have been seen returning a single wrong sample right at a window
  rollover.

## License

MIT © 2026 HikariLan &lt;i@hikarilan.life&gt;
