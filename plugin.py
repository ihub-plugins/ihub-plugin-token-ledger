"""Token Ledger adapter (standalone third-party ihub plugin).

Local AI compute observatory:
- Parses Claude Code, Codex, Gemini CLI, Qwen Code, Pi, omp, and Copilot CLI logs locally.
- Computes equivalent USD/CNY spend, prompt cache hit rate, cache savings, 90-day heatmap,
  and Agent -> Model -> Project Sankey flow.
- Exposes a refined visual panel, live wall card, HTTP API, MCP tools, and CLI subcommands.
"""

from __future__ import annotations

import importlib.util
import json
import mimetypes
import pathlib
import sys
from typing import Any

from fastapi import Body
from fastapi.responses import FileResponse, JSONResponse

from ihub.plugin_api import ToolError, clip, ok, translator

_HERE = pathlib.Path(__file__).resolve().parent
_PANEL_DIR = _HERE / "panel"


def _load_impl(name: str):
    spec = importlib.util.spec_from_file_location(f"ihub_plugin_token_ledger_{name}", _HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_PRICING = _load_impl("token_ledger_pricing")
sys.modules["token_ledger_pricing"] = _PRICING
_SCAN_MOD = _load_impl("token_ledger_scan")

t = translator("token-ledger")
_SCANNER = _SCAN_MOD.TokenLedgerScanner()

_ASSET_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}

_ALLOWED_ASSETS = frozenset({"style.css", "charts.js", "app.js"})


def _get_snapshot(*, days: int = 30, agent: str = "", project: str = "") -> dict[str, Any]:
    opts = _PRICING.load_options()
    return _SCANNER.snapshot(days=days, agent_filter=agent, project_filter=project, options=opts)


# ---------------------------------------------------------------- Wall card


HERO = """<!doctype html><meta charset="utf-8">
<style>
  :root { color-scheme: dark light; }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 2px 1px 0; color: #e8ecf1; background: transparent;
    font: 12px/1.35 system-ui, -apple-system, "PingFang SC", sans-serif;
    -webkit-font-smoothing: antialiased; overflow: hidden;
    display: flex; flex-direction: column; height: 100vh; justify-content: space-between;
  }
  body.light { color: #111827; }
  .top { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
  .hero-num { font-size: 24px; font-weight: 500; letter-spacing: -0.6px; font-variant-numeric: tabular-nums; }
  .hero-sub { font-size: 10.5px; color: #94a3b8; }
  body.light .hero-sub, body.light .meta, body.light .sub { color: #64748b; }
  .pills { display: flex; gap: 8px; align-items: baseline; }
  .chip { font-size: 10.5px; padding: 2px 6px; border-radius: 99px; background: rgba(52,211,153,.16); color: #34d399; font-variant-numeric: tabular-nums; }
  .chip.save { background: rgba(251,191,36,.16); color: #fbbf24; }
  body.light .chip { color: #059669; }
  body.light .chip.save { color: #b45309; }
  .bars { display: flex; align-items: flex-end; gap: 2.5px; height: 22px; margin: 3px 0; }
  .bar { flex: 1; border-radius: 2px; background: rgba(56,189,248,.32); min-height: 2px; }
  .bar.today { background: #38bdf8; }
  .list { display: flex; flex-direction: column; gap: 2.5px; overflow: hidden; }
  .row { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 11px; white-space: nowrap; }
  .name { overflow: hidden; text-overflow: ellipsis; font-weight: 500; }
  .meta { font-size: 10.5px; color: #94a3b8; font-variant-numeric: tabular-nums; flex: 0 0 auto; }
  .sub { font-size: 11px; color: #94a3b8; }
</style>
<div class="top">
  <div>
    <span class="hero-num" id="vToday">$0.00</span>
    <span class="hero-sub" id="lToday"></span>
  </div>
  <div class="pills">
    <span class="chip" id="vCache">0%</span>
    <span class="chip save" id="vSaved">$0</span>
  </div>
</div>
<div class="bars" id="bars"></div>
<div class="list" id="list"></div>
<script>
  const $ = (id) => document.getElementById(id)
  const paint = (msg) => {
    const d = msg.data || {}
    document.body.classList.toggle('light', msg.theme === 'light')
    const L = d.labels || {}
    $('vToday').textContent = d.today || '$0.00'
    $('lToday').textContent = L.today || 'Today'
    $('vCache').textContent = `${d.cache ?? 0}% ${L.cache || 'Cache'}`
    $('vSaved').textContent = `${L.saved || 'Saved'} ${d.saved || '$0'}`

    const bars = $('bars')
    bars.innerHTML = ''
    const series = Array.isArray(d.series) ? d.series : []
    const maxV = Math.max(0.01, ...series)
    series.forEach((v, i) => {
      const b = document.createElement('div')
      b.className = 'bar' + (i === series.length - 1 ? ' today' : '')
      b.style.height = `${Math.max(10, Math.round((v / maxV) * 100))}%`
      bars.append(b)
    })

    const list = $('list')
    list.innerHTML = ''
    const items = Array.isArray(d.items) ? d.items : []
    if (!items.length) {
      const p = document.createElement('div')
      p.className = 'sub'
      p.textContent = L.quiet || ''
      list.append(p)
      return
    }
    for (const it of items.slice(0, 3)) {
      const row = document.createElement('div')
      row.className = 'row'
      const nm = document.createElement('span')
      nm.className = 'name'
      nm.textContent = it.name || ''
      const mt = document.createElement('span')
      mt.className = 'meta'
      mt.textContent = it.cost || ''
      row.append(nm, mt)
      list.append(row)
    }
  }
  addEventListener('message', (event) => {
    const msg = event.data
    if (!msg || msg.type !== 'ihub:cell') return
    paint(msg)
  })
</script>
"""


def _status() -> str:
    snap = _get_snapshot(days=7)
    s = snap["summary"]
    if not s["period_tokens"]:
        return t("status.empty")
    return t("status.active", today=s["today_human"], hit=s["cache_hit_pct"])


def _tiles() -> list[dict[str, Any]]:
    return [
        {
            "id": "token-ledger.live",
            "zone": "status",
            "order": 56,
            "title": t("tile.title"),
            "source": "token-ledger:live",
            "stale_after": 120,
            "refresh": 30,
            "href": "/?tool=token-ledger",
            "group": "token-ledger",
            "critical": False,
            "enabled": True,
            "params": {},
            "fetch": _fetch_tiles,
            "span": "md",
            "page": 1,
        }
    ]


def _fetch_tiles(specs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    snap = _get_snapshot(days=14)
    s = snap["summary"]
    opts = snap["options"]
    cur = str(opts.get("currency") or "USD")
    rate = float(opts.get("usd_cny") or 7.25)

    summary = (
        t("tile.summary", today=s["today_human"], hit=s["cache_hit_pct"], tokens=s["today_tokens_human"])
        if s["period_tokens"]
        else t("tile.empty")
    )
    projs = snap["projects"][:4]
    detail = [
        {
            "text": t(
                "tile.detail.row",
                name=clip(p["name"], 20),
                cost=_PRICING.format_usd(p["usd"], cur, rate),
                tokens=_PRICING.format_tokens(p["tokens"]),
            )
        }
        for p in projs
    ]
    hero_items = [
        {
            "name": clip(p["name"], 22),
            "cost": _PRICING.format_usd(p["usd"], cur, rate),
        }
        for p in projs[:3]
    ]
    series = [d["usd"] for d in snap["daily"][-14:]]
    payload = ok(
        clip(summary, 80),
        status="warn" if s["daily_budget_pct"] >= 100.0 else "ok",
        detail=detail,
        updated_at=None,
        blocks=[
            {"label": t("tile.block.today"), "value": s["today_human"]},
            {"label": t("tile.block.cache"), "value": f"{s['cache_hit_pct']}%"},
            {"label": t("tile.block.saved"), "value": s["cache_saved_human"]},
        ],
        embed={
            "html": HERO,
            "data": {
                "today": s["today_human"],
                "cache": s["cache_hit_pct"],
                "saved": s["cache_saved_human"],
                "series": series,
                "items": hero_items,
                "labels": {
                    "today": t("hero.today"),
                    "cache": t("hero.cache"),
                    "saved": t("hero.saved"),
                    "quiet": t("hero.quiet"),
                },
            },
        },
    )
    return {spec["id"]: payload for spec in specs}


TOOL_META = {
    "ready": lambda: True,
    "status": _status,
    "tiles": _tiles,
}


# ---------------------------------------------------------------- HTTP routes


def _route_snapshot(days: int = 30, agent: str = "", project: str = "") -> dict[str, Any]:
    return _get_snapshot(days=days, agent=agent, project=project)


def _route_options_get() -> dict[str, Any]:
    return {
        "ok": True,
        "options": _PRICING.load_options(),
        "theme": _PRICING.host_theme(),
        "path": str(_PRICING.config_path()),
    }


def _route_options_save(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ToolError(t("err.bad_options"))
    saved = _PRICING.save_options(payload)
    return {"ok": True, "options": saved, "path": str(_PRICING.config_path())}


def _route_asset(name: str):
    if not name or "/" in name or "\\" in name or ".." in name or name not in _ALLOWED_ASSETS:
        return JSONResponse(status_code=404, content={"ok": False, "error": t("err.not_found", name=name)})
    target = (_PANEL_DIR / name).resolve()
    if _PANEL_DIR.resolve() not in target.parents or not target.is_file():
        return JSONResponse(status_code=404, content={"ok": False, "error": t("err.not_found", name=name)})
    media = _ASSET_TYPES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target, media_type=media)


# ---------------------------------------------------------------- MCP face


def mcp_summary(days: int = 7, agent: str = "", project: str = "") -> dict[str, Any]:
    snap = _get_snapshot(days=days, agent=agent, project=project)
    return {
        "ok": True,
        "days": snap["days"],
        "summary": snap["summary"],
        "agents": snap["agents"],
        "models": snap["models"][:8],
        "projects": snap["projects"][:10],
    }


def mcp_projects(days: int = 30) -> dict[str, Any]:
    snap = _get_snapshot(days=days)
    return {
        "ok": True,
        "days": snap["days"],
        "period_usd": snap["summary"]["period_usd"],
        "projects": snap["projects"][:25],
    }


# ---------------------------------------------------------------- CLI face


def _cli_status(days: int = 7, agent: str = "", json_out: bool = False) -> int:
    snap = _get_snapshot(days=days, agent=agent)
    if json_out:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
        return 0
    s = snap["summary"]
    if not s["period_tokens"]:
        print(t("cli.empty", days=days))
        return 0
    print(
        t(
            "cli.header",
            days=days,
            today=s["today_human"],
            period=s["period_human"],
            hit=s["cache_hit_pct"],
            saved=s["cache_saved_human"],
        )
    )
    opts = snap["options"]
    cur, rate = str(opts["currency"]), float(opts["usd_cny"])
    for p in snap["projects"][:8]:
        print(
            f"  {clip(p['name'], 22):22s}  {_PRICING.format_usd(p['usd'], cur, rate):>10s}  "
            f"{_PRICING.format_tokens(p['tokens']):>8s}  cache={p['cache_hit_pct']:>5.1f}%"
        )
    return 0


def _cli_projects(days: int = 30, json_out: bool = False) -> int:
    snap = _get_snapshot(days=days)
    if json_out:
        print(json.dumps({"ok": True, "days": days, "projects": snap["projects"]}, ensure_ascii=False, indent=2))
        return 0
    opts = snap["options"]
    cur, rate = str(opts["currency"]), float(opts["usd_cny"])
    print(t("cli.projects.header", days=days, total=snap["summary"]["period_human"]))
    for p in snap["projects"][:20]:
        print(
            f"  {clip(p['name'], 24):24s}  {_PRICING.format_usd(p['usd'], cur, rate):>10s}  "
            f"{_PRICING.format_tokens(p['tokens']):>8s}  cache={p['cache_hit_pct']:>5.1f}%  "
            f"sessions={p['sessions']}"
        )
    return 0


def _cli_snapshot(days: int = 30, agent: str = "") -> int:
    snap = _get_snapshot(days=days, agent=agent)
    print(json.dumps(snap, ensure_ascii=False, indent=2))
    return 0
