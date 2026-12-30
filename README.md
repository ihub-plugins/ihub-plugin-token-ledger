# Token Ledger plugin for ihub (Go)

Standalone pure-Go external plugin for ihub: local AI compute observatory. Reads Claude Code, Codex,
Cindy (SQLite), Hermes (SQLite), Antigravity, DSH (JSONL/zstd), Gemini CLI, Qwen Code, Pi, omp and
Copilot CLI session logs locally (zero network calls, zero API keys) with mtime+size+WAL caching.

独立的纯 Go 外部插件（`CGO_ENABLED=0` 纯 Go SQLite + 纯 Go zstd 解压），通过标准插件协议与 ihub 通信。

## Build, test, install

```bash
make test       # offline tests with synthetic logs, zstd data and temp SQLite fixtures
make build      # bundle in dist/token-ledger/
make install    # installs to ~/.ihub/plugins/token-ledger via ihub plugin install
```

## Endpoints

- `GET /api/token-ledger/snapshot?days=30&agent=&project=` — totals, 90-day heatmap, hourly today, Sankey flow, top sessions
- `GET /api/token-ledger/options` / `POST /api/token-ledger/options` — currency (`USD`/`CNY`), FX rate and budgets
- `GET /api/token-ledger/assets/{style.css|charts.js|app.js}`

Wall tile: `token-ledger.live` (live embed card). Options file: `~/.ihub/token-ledger.json` (unchanged).

## License

MIT.
