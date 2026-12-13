# Token Ledger — ihub Plugin

Local-first AI coding token & cost telemetry instrument for **ihub**. Reads session logs directly from your local coding agents — zero API keys, zero network calls, 100% offline.

## Highlights

- **Multi-Agent Local Scanner**: Auto-discovers and parses session logs from **Claude Code**, **Codex**, **Cindy**, **Hermes**, **Antigravity**, **DSH (DeepSeek Harness)**, **Gemini CLI**, **Qwen Code**, **Pi**, **omp**, and **Copilot CLI** with `mtime + size` (and SQLite WAL) incremental caching and streaming `message.id` deduplication.
- **Swiss-Instrument Bento Dashboard**: Dark & light adaptive UI (`#080b12` obsidian / `#f5f7fb` paper) with tabular numerals, USD/CNY live toggle, 7D / 30D / 90D window switcher, and interactive agent/project filtering.
- **Zero-Dependency High-DPI Visualizations**:
  - **Cache Hit Rate Radial Gauge** — animated SVG arc showing exact prompt-cache efficiency and dollars saved.
  - **Daily Spend Rhythm** — smooth Catmull-Rom cubic Bezier spline area chart with hover crosshair.
  - **90-Day Burn Heatmap** — GitHub-style daily intensity grid with top-model tooltips.
  - **Interactive Sankey Flow** — `Agent → Model → Project` cost attribution with gradient Bezier ribbons and hover path highlighting.
  - **Project Leaderboard & Models / Sessions Inspector**.
- **Wall Hero Card**: Compact live telemetry card right on the ihub wall (today's spend, cache hit %, savings, 14-day sparkline, top 3 projects).
- **Three Faces**: HTTP API (`/api/token-ledger/*`), MCP tools (`token_ledger_summary`, `token_ledger_projects`), and CLI (`ihub token-ledger [status|projects|snapshot]`).

## Install into ihub

```bash
ihub plugin install /Users/yifeitao/Projects/ihub/ihub-plugin-token-ledger --id token-ledger --force
```

## Verify Locally

```bash
python3 scripts/verify.py
```

## Supported Local Paths

| Agent | Default Session Path | Env Override |
| --- | --- | --- |
| Claude Code | `~/.claude/projects/*/*.jsonl` (+ `subagents/*.jsonl`) | `CLAUDE_CONFIG_DIR` |
| Codex | `~/.codex/sessions/*/*/*/rollout-*.jsonl` | `CODEX_HOME` |
| Cindy | `~/Library/Application Support/CindyGlobal/cindy-*.db` (RO SQLite) | `CINDY_HOME` |
| Hermes | `~/.hermes/state.db` (RO SQLite) | `HERMES_HOME` |
| Antigravity | `~/.gemini/antigravity/brain/*/.system_generated/logs/transcript.jsonl` | `ANTIGRAVITY_HOME` |
| DSH (DeepSeek Harness) | `~/.dsh/sessions/*/*/session.v4.jsonl[.zstd]` | `DSH_HOME` |
| Gemini CLI | `~/.gemini/tmp/*/chats/session-*.json` | `GEMINI_HOME` |
| Qwen Code | `~/.qwen/tmp/*/chats/session-*.json` | `QWEN_HOME` |
| Pi | `~/.pi/agent/sessions/*/*.jsonl` | `PI_CODING_AGENT_DIR` |
| omp | `~/.omp/agent/sessions/*/*.jsonl` | — |
| Copilot CLI | `~/.copilot/session-state/*/events.jsonl` | — |

## License

MIT
