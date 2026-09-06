# agent-quota-cap

**English** · [简体中文](#简体中文)

Read the **live subscription quota** of the coding agents you orchestrate with — Claude Code
(5-hour / 7-day windows) and Codex CLI (weekly window) — and turn it into a **safe concurrency
cap** for sub-agents, plus a **debounced watchdog** that pauses new dispatches when the window
runs LOW and cancels running agents when it turns CRITICAL, so the orchestrating session never
starves itself.

Everything is standard-library Python (≥ 3.10). Credentials are read locally and never printed;
only percentages and reset times leave the process.

## Install (skills.sh)

```bash
npx skills add shaokeyibb/agent-quota-cap          # project scope
npx skills add shaokeyibb/agent-quota-cap -g       # user scope (all projects)
```

The skill is installed as `agent-quota-cap/` with `SKILL.md` and a `scripts/` folder; your
agent reads `SKILL.md` and runs the scripts.

## What it reads

| Provider | Credential (local, never printed) | Endpoint | Windows |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` → `claudeAiOauth.accessToken` | `GET https://api.anthropic.com/api/oauth/usage` (the status-line source) | 5-hour + 7-day |
| Codex CLI | `~/.codex/auth.json` → `tokens.access_token`, `tokens.account_id` | `GET https://chatgpt.com/backend-api/wham/usage` (the TUI `/status` source) | Pro: a single 7-day window (no 5-hour window); per-model extras in `additional_rate_limits` |

Both providers report `utilization` / `used_percent` as a **0–100 percentage**. A common bug is
to treat small values as 0–1 fractions and multiply by 100 — that reads a freshly reset window
(1 % used) as 0 % left. These scripts do not do that.

## Usage

```bash
python scripts/claude_quota.py            # claude: 5h: 87.0% left (resets in 1.5h) | 7d: 97.0% left (resets in 162.7h)
python scripts/codex_quota.py             # codex(pro): 7d: 97.0% left (resets in 166.5h)
python scripts/claude_quota.py --json     # normalized: {ok, provider, windows:[{name, used_pct, left_pct, resets_in_h, ...}]}

python scripts/cap.py --provider claude --alive 2
# cap=4 free=2 state=ok lowest=5h:87.0% alive=2 cost=15.0% reserve=30.0% horizon=2.0h
python scripts/cap.py --provider codex --alive 1
# cap=8 free=7 state=ok lowest=7d:97.0% alive=1 cost=4.0% reserve=10.0%

python scripts/quota_watch.py --provider claude --interval 300 \
    --on-low "touch quota.low" --on-critical "bash cancel-subagents.sh"
```

### The cap

```
cap  = clamp(floor((lowest_left_pct − reserve_pct) / cost_pct), 0, max)
free = max(0, cap − alive)
```

`state` is `ok`, `low` (below `--low-pct`, default 30 % — stop starting agents; cap forced to 0)
or `critical` (below `--kill-pct`, default 10 % — cancel running agents). Exit codes mirror the
state (0 / 30 / 10; 2 when the provider is unavailable) so shell dispatchers can gate on them.

Defaults are calibrations, not constants — override with `--cost-pct`, `--reserve-pct`, `--max`:

| Provider | Default cost | Reserve | Max | Basis |
| --- | --- | --- | --- | --- |
| Claude Code (Opus) | 7.5 % of the 5-hour window per agent-hour, horizon `min(hours_to_reset, 2)` | 30 % | 10 | one day of running ~4 parallel `claude -p` agents |
| Codex CLI (Pro) | 4 % of the weekly window per agent | 10 % | 8 | ~25 mixed light/xhigh `codex exec` agents exhausted one week |

### The watchdog

`quota_watch.py` polls every `--interval` seconds, appends one line per poll to `--log`, rewrites
`--state-file` with the latest JSON (so other tools can read the cap without calling the
provider), and fires `--on-low` / `--on-critical` once per episode. CRITICAL requires **two
consecutive** polls below the kill line: providers have been observed returning a single bogus
sample right at a window rollover, and one bad reading must never kill anything.

### Wiring it into a dispatcher

Pass the cap to whatever starts your sub-agents, and let its preflight refuse once the alive
count reaches it:

```bash
cap=$(python scripts/cap.py --provider codex --json | python -c 'import json,sys;print(json.load(sys.stdin)["cap"])')
CODEX_CAP=$cap bash dispatch.sh codex my-task /path/to/worktree brief.md
```

```bash
# inside dispatch.sh
n=$(ps -eo args | grep -c '^node .*codex exec')      # count real agent processes, not wrappers
[ "$n" -lt "${CODEX_CAP:-8}" ] || { echo "cap reached ($n/$CODEX_CAP)"; exit 2; }
```

### Remote build boxes

Run the quota scripts **where the credential lives** and ship the one-line JSON back:

```bash
ssh build-box 'python3 /opt/agent-quota-cap/scripts/codex_quota.py --json' > codex.json
python scripts/cap.py --provider codex --from-json codex.json --alive "$(ssh build-box "ps -eo args | grep -c '^node .*codex exec'")"
```

## Field notes

- Codex Pro's main limit has **no 5-hour window**; a heavy day can spend the entire week, and
  `codex exec` then aborts with `You've hit your usage limit … try again at <reset time>`.
- Claude's 5-hour window resets on a rolling schedule; the cap uses at most a 2-hour planning
  horizon so a window that resets in 30 minutes does not block dispatch.
- Never log tokens. Never `print` the raw provider payload in a shared log.

## License

MIT © 2026 HikariLan &lt;i@hikarilan.life&gt;

---

# 简体中文

**[English](#agent-quota-cap)** · 简体中文

读取你用来编排的编码代理的**实时订阅额度**——Claude Code（5 小时 / 7 天窗口）与 Codex CLI（周窗口）——把它换算成子代理的**安全并发上限（cap）**，再配一个**带去抖的看门狗**：窗口余量走低（LOW）时停止派新代理，进入危险区（CRITICAL）时取消在跑的代理，保证编排会话本身不会把自己的额度耗光。

全部脚本只用 Python 标准库（≥ 3.10）。凭据只在本机读取、绝不打印；离开进程的只有百分比和重置时间。

## 安装（skills.sh）

```bash
npx skills add shaokeyibb/agent-quota-cap          # 项目级
npx skills add shaokeyibb/agent-quota-cap -g       # 用户级（所有项目）
```

安装后得到 `agent-quota-cap/` 目录（`SKILL.md` + `scripts/`）；代理读 `SKILL.md`、运行脚本。

## 读什么

| 提供方 | 本机凭据（绝不打印） | 端点 | 窗口 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` → `claudeAiOauth.accessToken` | `GET https://api.anthropic.com/api/oauth/usage`（状态栏同源） | 5 小时 + 7 天 |
| Codex CLI | `~/.codex/auth.json` → `tokens.access_token`、`tokens.account_id` | `GET https://chatgpt.com/backend-api/wham/usage`（TUI `/status` 同源） | Pro 计划只有一个 7 天窗口（没有 5 小时窗口）；按模型的附加限额在 `additional_rate_limits` |

两家的 `utilization` / `used_percent` 都是 **0–100 的百分比**。常见 bug 是把小数值当 0–1 的分数再乘 100——刚重置的窗口（用了 1%）会被读成剩 0%。这些脚本不会这么做。

## 用法

```bash
python scripts/claude_quota.py            # claude: 5h: 87.0% left (resets in 1.5h) | 7d: 97.0% left (resets in 162.7h)
python scripts/codex_quota.py             # codex(pro): 7d: 97.0% left (resets in 166.5h)
python scripts/claude_quota.py --json     # 归一化 JSON：{ok, provider, windows:[{name, used_pct, left_pct, resets_in_h, ...}]}

python scripts/cap.py --provider claude --alive 2
# cap=4 free=2 state=ok lowest=5h:87.0% alive=2 cost=15.0% reserve=30.0% horizon=2.0h
python scripts/cap.py --provider codex --alive 1
# cap=8 free=7 state=ok lowest=7d:97.0% alive=1 cost=4.0% reserve=10.0%

python scripts/quota_watch.py --provider claude --interval 300 \
    --on-low "touch quota.low" --on-critical "bash cancel-subagents.sh"
```

### cap 的算法

```
cap  = clamp(floor((最低窗口余量% − 预留%) / 每代理成本%), 0, max)
free = max(0, cap − 在跑数)
```

`state` 取 `ok`、`low`（低于 `--low-pct`，默认 30%——不再派新代理，cap 强制为 0）或 `critical`（低于 `--kill-pct`，默认 10%——取消在跑代理）。退出码与状态一致（0 / 30 / 10；提供方不可用为 2），shell 派发器可以直接按退出码闸门。

默认值是标定值不是常数，可用 `--cost-pct`、`--reserve-pct`、`--max` 覆盖：

| 提供方 | 默认每代理成本 | 预留 | 上限 | 标定依据 |
| --- | --- | --- | --- | --- |
| Claude Code（Opus） | 5 小时窗口的 7.5% / 代理·小时，规划视界 `min(距重置小时数, 2)` | 30% | 10 | 一天并行跑约 4 把 `claude -p` |
| Codex CLI（Pro） | 周窗口的 4% / 代理 | 10% | 8 | 约 25 把 light/xhigh 混合的 `codex exec` 用光一周 |

### 看门狗

`quota_watch.py` 每 `--interval` 秒轮询一次，每次向 `--log` 追加一行、把最新 JSON 重写到 `--state-file`（其它工具无需再调提供方即可读 cap），并在每个 episode 里各触发一次 `--on-low` / `--on-critical`。CRITICAL 要求**连续两次**轮询都低于杀线：提供方在窗口翻转的瞬间被观察到会回一个离谱的样本，一次坏读数绝不能杀任何东西。

### 接进派发器

把 cap 交给启动子代理的脚本，让它的先验在在跑数达到 cap 时拒绝：

```bash
cap=$(python scripts/cap.py --provider codex --json | python -c 'import json,sys;print(json.load(sys.stdin)["cap"])')
CODEX_CAP=$cap bash dispatch.sh codex my-task /path/to/worktree brief.md
```

```bash
# dispatch.sh 里
n=$(ps -eo args | grep -c '^node .*codex exec')      # 只数真正的代理进程，不数包装层
[ "$n" -lt "${CODEX_CAP:-8}" ] || { echo "cap reached ($n/$CODEX_CAP)"; exit 2; }
```

### 远端构建机

额度脚本要在**凭据所在的机器**上跑，把一行 JSON 带回来：

```bash
ssh build-box 'python3 /opt/agent-quota-cap/scripts/codex_quota.py --json' > codex.json
python scripts/cap.py --provider codex --from-json codex.json --alive "$(ssh build-box "ps -eo args | grep -c '^node .*codex exec'")"
```

## 实战笔记

- Codex Pro 的主限额**没有 5 小时窗口**；忙一天可以把整周花光，之后 `codex exec` 会直接以 `You've hit your usage limit … try again at <重置时间>` 中止。
- Claude 的 5 小时窗口滚动重置；cap 的规划视界最多 2 小时，所以半小时后就重置的窗口不会白白挡住派发。
- 绝不记录 token，绝不把提供方原始载荷打进共享日志。

## 许可证

MIT © 2026 HikariLan &lt;i@hikarilan.life&gt;
