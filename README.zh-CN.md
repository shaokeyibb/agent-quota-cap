# agent-quota-cap

[English](README.md) · 简体中文

一个 [agent skill](https://skills.sh/)：让你的编码代理**知道自己的订阅额度**——Claude Code、Codex CLI 与 Antigravity CLI（`agy`）——并用起来：派出子代理之前先算出还能安全地起几把；长任务进行中可以盯着窗口，在编排会话把自己饿死之前暂停派发或取消子代理。

不挑套餐：你的计划有什么限额窗口（5 小时、周窗口、按模型的附加限额）它就报什么，代理永远跟着余量最低的那个走。

## 安装

```bash
npx skills add shaokeyibb/agent-quota-cap -g     # 用户级，所有项目可用
npx skills add shaokeyibb/agent-quota-cap        # 只装到当前项目
```

需要代理所在机器有 Python ≥ 3.10，以及在你关心额度的那台机器上已登录的 Claude Code、Codex CLI 和/或 Antigravity CLI（`agy`）。

## 装好后可以这样对代理说

代理会读 `SKILL.md`，然后能按需做这些事：

- 「我现在 Claude / Codex / Antigravity 还剩多少额度？」
- 「Gemini 额度还剩多少？经 agy 调 Claude 的额度还剩多少？」
- 「在不把我额度耗光的前提下你还能再派几把子代理？就按这个数派。」
- 「干活的时候盯着额度：低于 30% 停止派新的，低于 10% 把在跑的都取消。」
- 「那把子代理报 *usage limit* 死了——窗口是真的用光了吗？」

典型回答形如 `claude: 5h: 87% left (resets in 1.5h) | 7d: 97% left` 和 `cap=4 free=2 state=ok lowest=5h:87%`。

## 它读什么、绝不做什么

| 提供方 | 本机读取的凭据 | 调用的端点 | 窗口 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/.credentials.json` | `api.anthropic.com/api/oauth/usage`——与 Claude Code 状态栏同源 | 5 小时与 7 天 |
| Codex CLI | `~/.codex/auth.json` | `chatgpt.com/backend-api/wham/usage`——与 Codex TUI 的 `/status` 同源 | 套餐定义的主窗口 + 可选次窗口（如 Plus：5 小时 + 周窗口），以及按模型的附加限额 |
| Antigravity CLI（`agy`） | `~/.gemini/antigravity-cli/antigravity-oauth-token` | `daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary`——`agy` 自己调用的 Cloud Code Assist 接口 | 两个模型组，各有 5 小时与周两个桶：**Gemini** 与**第三方（Claude / GPT）** |

对 `agy`，告诉代理你的子代理用哪个模型（`AGY_QUOTA_MODEL=claude-sonnet-5-5-high`，id 见 `agy models`），cap 就跟着该模型所在的组走——`gemini*` 开头的 id 用 Gemini 桶，其余用第三方桶；不指定则取所有桶中最低的。访问令牌将过期（或接口返回 401）时，脚本会跑一次 `agy models` 让 `agy` 自己刷新凭据并重试一次——本仓不保存任何 OAuth 客户端密钥。这是未公开的私有接口，需要 `User-Agent` 形如 `antigravity/cli/<版本>`（脚本发送本机 `agy --version`），Google 一旦改动脚本就会失效。

token 绝不离开进程，绝不打印、绝不写日志；代理只看得到百分比和重置时间。不经过任何第三方服务。全部脚本只用 Python 标准库。

## 标定

cap = `floor((最低窗口余量 − 预留) / 每代理成本)`，再封顶。每代理成本的默认值来自一天跑约 25 把混合子代理的实测，是起点不是真理。如果代理估得偏松或偏紧，让它调——旋钮都写在 `SKILL.md`（短窗口用 `--cost-hourly-pct`，周窗口用 `--cost-flat-pct`，另有 `--reserve-pct`、`--max`）。

## 实战笔记

- 谁最低谁说了算：一阵猛派时是 5 小时窗口，忙了一周后是周窗口。只有周窗口的套餐，忙一天可以把整周花光。
- 看门狗要**连续两次**读数低于杀线才会取消任何东西——提供方在窗口翻转的瞬间被观察到会回一个错误样本。

## 许可证

MIT © 2026 HikariLan &lt;i@hikarilan.life&gt;
