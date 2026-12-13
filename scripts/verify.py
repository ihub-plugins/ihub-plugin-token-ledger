#!/usr/bin/env python3
"""Self-contained verification script for ihub-plugin-token-ledger."""

from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import token_ledger_pricing as pricing  # noqa: E402
import token_ledger_scan as scanner_mod  # noqa: E402


def _collect_at_keys(obj, out: set[str]) -> None:
    if isinstance(obj, str):
        if obj.startswith("@") and len(obj) > 1:
            out.add(obj[1:])
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_at_keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _collect_at_keys(v, out)


def check_manifest_and_locales() -> None:
    manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
    assert manifest.get("schema") == 1, "schema must be 1"
    assert manifest.get("id") == "token-ledger", "id must be token-ledger"
    panel_rel = (manifest.get("presentation") or {}).get("panel")
    assert panel_rel and (ROOT / panel_rel).is_file(), f"missing panel file: {panel_rel}"

    for asset in ("panel/index.html", "panel/style.css", "panel/charts.js", "panel/app.js"):
        p = ROOT / asset
        assert p.is_file(), f"missing asset: {asset}"
        text = p.read_text(encoding="utf-8")
        for forbidden in ("https://cdn", "unpkg.com", "jsdelivr.net", "fonts.googleapis.com"):
            assert forbidden not in text, f"forbidden external CDN in {asset}: {forbidden}"

    en = json.loads((ROOT / "locales" / "en.json").read_text(encoding="utf-8"))
    zh = json.loads((ROOT / "locales" / "zh-CN.json").read_text(encoding="utf-8"))
    assert set(en.keys()) == set(zh.keys()), (
        f"locale key mismatch: en-zh={set(en) - set(zh)}, zh-en={set(zh) - set(en)}"
    )

    at_keys: set[str] = set()
    _collect_at_keys(manifest, at_keys)
    plugin_src = (ROOT / "plugin.py").read_text(encoding="utf-8")
    t_keys = set(re.findall(r'\bt\(\s*["\']([a-zA-Z0-9_.-]+)["\']', plugin_src))
    needed = at_keys | t_keys
    missing_en = needed - set(en.keys())
    missing_zh = needed - set(zh.keys())
    assert not missing_en, f"missing en locale keys: {sorted(missing_en)}"
    assert not missing_zh, f"missing zh-CN locale keys: {sorted(missing_zh)}"

    # Field length constraints from ihub plugin spec
    for loc_name, loc in (("en", en), ("zh-CN", zh)):
        name_val = loc[manifest["name"][1:]] if manifest["name"].startswith("@") else manifest["name"]
        desc_val = loc[manifest["description"][1:]] if manifest["description"].startswith("@") else manifest["description"]
        assert len(name_val) <= 30, f"{loc_name} name too long ({len(name_val)}): {name_val}"
        assert len(desc_val) <= 120, f"{loc_name} description too long ({len(desc_val)}): {desc_val}"
        for k, v in loc.items():
            if k.startswith("tile.") and k.endswith(".title"):
                assert len(v) <= 16, f"{loc_name} {k} too long ({len(v)}): {v}"

    print(f"[OK] manifest + locales ({len(en)} keys, 100% parity) + offline panel assets")


def check_pricing() -> None:
    actual, saved = pricing.compute_cost(
        "claude-sonnet-4-20250514",
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=2_000_000,
        cache_write_tokens=0,
    )
    # 1M * 3.0 + 0.1M * 15.0 + 2M * 0.30 = 3.0 + 1.5 + 0.6 = 5.10
    # saved = (3.0 - 0.30) * 2M = 5.40
    assert abs(actual - 5.10) < 1e-6, f"unexpected actual cost: {actual}"
    assert abs(saved - 5.40) < 1e-6, f"unexpected saved cost: {saved}"
    assert pricing.pretty_model("claude-sonnet-4-20250514") == "claude-sonnet-4"
    assert pricing.format_usd(12.345, "USD") == "$12.35"
    assert pricing.format_usd(10.0, "CNY", 7.25) == "¥72.50"
    print("[OK] pricing & currency formatting math")


def check_synthetic_scanner() -> None:
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = pathlib.Path(tmp)
        claude_proj = tmp_path / "claude" / "projects" / "-Users-dev-Projects-ihub"
        claude_proj.mkdir(parents=True)
        # Emit two chunks with the same message.id to verify deduplication
        claude_lines = [
            json.dumps({
                "timestamp": now_iso,
                "cwd": "/Users/dev/Projects/ihub",
                "message": {
                    "id": "msg_001",
                    "model": "claude-sonnet-4-20250514",
                    "usage": {
                        "input_tokens": 5000,
                        "output_tokens": 500,
                        "cache_read_input_tokens": 20000,
                        "cache_creation_input_tokens": 1000,
                    },
                },
            }),
            json.dumps({
                "timestamp": now_iso,
                "cwd": "/Users/dev/Projects/ihub",
                "message": {
                    "id": "msg_001",
                    "model": "claude-sonnet-4-20250514",
                    "usage": {
                        "input_tokens": 5000,
                        "output_tokens": 1200,
                        "cache_read_input_tokens": 20000,
                        "cache_creation_input_tokens": 1000,
                    },
                },
            }),
        ]
        (claude_proj / "sess-claude.jsonl").write_text("\n".join(claude_lines) + "\n", encoding="utf-8")

        codex_dir = tmp_path / "codex" / "sessions" / "2026" / "12" / "08"
        codex_dir.mkdir(parents=True)
        codex_line = json.dumps({
            "timestamp": now_iso,
            "payload": {
                "cwd": "/Users/dev/Projects/net-atlas",
                "model": "gpt-5-codex",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 30000,
                        "cached_input_tokens": 20000,
                        "output_tokens": 2000,
                    }
                },
            },
        })
        (codex_dir / "rollout-001.jsonl").write_text(codex_line + "\n", encoding="utf-8")

        gemini_dir = tmp_path / "gemini" / "tmp" / "token-ledger" / "chats"
        gemini_dir.mkdir(parents=True)
        gemini_doc = {
            "messages": [
                {
                    "timestamp": now_iso,
                    "model": "gemini-2.5-pro",
                    "tokens": {"input": 15000, "cached": 10000, "output": 1500, "thoughts": 500},
                }
            ]
        }
        (gemini_dir / "session-001.json").write_text(json.dumps(gemini_doc), encoding="utf-8")

        # Antigravity transcript.jsonl
        agy_dir = tmp_path / "antigravity" / "brain" / "conv-agy-01" / ".system_generated" / "logs"
        agy_dir.mkdir(parents=True)
        agy_lines = [
            json.dumps({
                "type": "PLANNER_RESPONSE",
                "created_at": now_iso,
                "model": "gemini-2.5-pro",
                "input_tokens": 12000,
                "cache_read_tokens": 30000,
                "output_tokens": 2500,
                "tool_calls": [{"name": "view_file", "args": {"Path": '"/Users/dev/Projects/sublucis/main.py"'}}],
            })
        ]
        (agy_dir / "transcript.jsonl").write_text("\n".join(agy_lines) + "\n", encoding="utf-8")

        # DSH session.v4.jsonl
        dsh_dir = tmp_path / "dsh" / "sessions" / "proj-a" / "sess-dsh-01"
        dsh_dir.mkdir(parents=True)
        dsh_lines = [
            json.dumps({"type": "session", "id": "sess-dsh-01", "cwd": "/Users/dev/Projects/feedgraph", "createdAt": now_iso}),
            json.dumps({"type": "model/selection", "data": {"model": "deepseek-reasoner"}}),
            json.dumps({
                "type": "turn/end",
                "time": now_iso,
                "data": {
                    "usage": {
                        "prompt_cache_hit_tokens": 25000,
                        "prompt_cache_miss_tokens": 5000,
                        "completion_tokens": 3000,
                    }
                },
            }),
        ]
        (dsh_dir / "session.v4.jsonl").write_text("\n".join(dsh_lines) + "\n", encoding="utf-8")

        # Cindy read-only SQLite DB
        import sqlite3
        cindy_dir = tmp_path / "cindy"
        cindy_dir.mkdir(parents=True)
        now_ms = int(datetime.datetime.now().timestamp() * 1000)
        today_str = datetime.datetime.now().strftime("%Y-%m-%d")
        cindy_conn = sqlite3.connect(str(cindy_dir / "cindy-main.db"))
        cindy_conn.execute(
            "CREATE TABLE sessions (id TEXT, working_dir TEXT, project_dir TEXT, model TEXT, status TEXT, hidden_at INTEGER, created_at INTEGER, updated_at INTEGER, last_activity_at INTEGER, context_tokens INTEGER)"
        )
        cindy_conn.execute("CREATE TABLE daily_session_usage (session_id TEXT, day TEXT, tokens INTEGER)")
        cindy_conn.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, 'active', NULL, ?, ?, ?, 0)",
            ("cindy-s1", "/Users/dev/Projects/ihub", "/Users/dev/Projects/ihub", "claude-sonnet-4", now_ms, now_ms, now_ms),
        )
        cindy_conn.execute("INSERT INTO daily_session_usage VALUES ('cindy-s1', ?, 40000)", (today_str,))
        cindy_conn.commit()
        cindy_conn.close()

        # Hermes read-only SQLite DB
        hermes_dir = tmp_path / "hermes"
        hermes_dir.mkdir(parents=True)
        now_sec = datetime.datetime.now().timestamp()
        hermes_conn = sqlite3.connect(str(hermes_dir / "state.db"))
        hermes_conn.execute(
            "CREATE TABLE sessions (id TEXT, source TEXT, model TEXT, started_at REAL, ended_at REAL, last_activity_at REAL, input_tokens INTEGER, output_tokens INTEGER, cwd TEXT, archived INTEGER)"
        )
        hermes_conn.execute(
            "INSERT INTO sessions VALUES ('hermes-s1', 'cli', 'claude-opus-4', ?, ?, ?, 18000, 3200, '/Users/dev/Projects/jianzhen', 0)",
            (now_sec, now_sec, now_sec),
        )
        hermes_conn.commit()
        hermes_conn.close()

        env_backup = {
            k: os.environ.get(k)
            for k in (
                "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_HOME", "QWEN_HOME",
                "ANTIGRAVITY_HOME", "DSH_HOME", "CINDY_HOME", "HERMES_HOME", "IHUB_CONFIG_DIR",
            )
        }
        try:
            os.environ["CLAUDE_CONFIG_DIR"] = str(tmp_path / "claude")
            os.environ["CODEX_HOME"] = str(tmp_path / "codex")
            os.environ["GEMINI_HOME"] = str(tmp_path / "gemini")
            os.environ["QWEN_HOME"] = str(tmp_path / "qwen-empty")
            os.environ["ANTIGRAVITY_HOME"] = str(tmp_path / "antigravity")
            os.environ["DSH_HOME"] = str(tmp_path / "dsh")
            os.environ["CINDY_HOME"] = str(cindy_dir)
            os.environ["HERMES_HOME"] = str(hermes_dir)
            os.environ["IHUB_CONFIG_DIR"] = str(tmp_path / "ihub-cfg")

            sc = scanner_mod.TokenLedgerScanner()
            snap = sc.snapshot(days=30)
            assert snap["ok"] is True
            assert len(snap["daily"]) == 90
            agent_ids = {a["id"] for a in snap["agents"]}
            expected = {"claude", "codex", "gemini", "antigravity", "dsh", "cindy", "hermes"}
            assert agent_ids == expected, f"expected {expected}, got {agent_ids}"
            assert snap["summary"]["period_usd"] > 0
            assert snap["summary"]["cache_hit_pct"] > 30
            assert snap["summary"]["cache_saved_usd"] > 0
            assert len(snap["sankey"]["links"]) >= 10
            # Verify Claude deduplication (1200 output, not 1700)
            claude_agent = next(a for a in snap["agents"] if a["id"] == "claude")
            assert claude_agent["out"] == 1200, f"dedup failed: {claude_agent['out']}"
            # Verify Antigravity project inference from tool_calls
            agy_sess = next(s for s in snap["sessions"] if s["agent"] == "antigravity")
            assert agy_sess["project"] == "sublucis", f"unexpected agy project: {agy_sess['project']}"
            # Verify DSH cache hit parsing
            dsh_agent = next(a for a in snap["agents"] if a["id"] == "dsh")
            assert dsh_agent["cr"] == 25000 and dsh_agent["in"] == 5000, f"unexpected dsh: {dsh_agent}"
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    print("[OK] synthetic 7-agent scan (Claude + Codex + Gemini + Antigravity + DSH + Cindy + Hermes)")


def check_worktree_resolution() -> None:
    # 1. Live git worktree (.git file -> real repo/.git/worktrees/<wt> + commondir)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp)
        repo_git = root / "ihub" / ".git"
        wt_meta = repo_git / "worktrees" / "humble-leakey"
        wt_meta.mkdir(parents=True)
        (wt_meta / "commondir").write_text("../..\n", encoding="utf-8")

        wt_dir = root / "ephemeral" / "humble-leakey"
        wt_dir.mkdir(parents=True)
        (wt_dir / ".git").write_text(f"gitdir: {wt_meta}\n", encoding="utf-8")
        assert scanner_mod._project_from_cwd(str(wt_dir)) == "ihub"

    # 2. Deleted worktree path heuristics (Claude / Codex / Conductor / Cursor / .worktrees)
    assert scanner_mod._project_from_cwd("/nonexistent/Projects/ihub/.claude/worktrees/humble-leakey") == "ihub"
    assert scanner_mod._project_from_cwd("/nonexistent/.codex/worktrees/9a3f/net-atlas") == "net-atlas"
    assert scanner_mod._project_from_cwd("/nonexistent/conductor/workspaces/sublucis/tender-leakey") == "sublucis"
    assert scanner_mod._project_from_cwd("/nonexistent/Projects/feedgraph/.worktrees/tender-leakey") == "feedgraph"
    assert scanner_mod._project_from_cwd("/nonexistent/Projects/ihub-worktrees/humble-leakey") == "ihub"
    assert scanner_mod._claude_project_name("-Users-dev-Projects-ihub--claude-worktrees-humble-leakey") == "ihub"
    print("[OK] git worktree & deleted worktree path -> real project attribution")


def check_live_smoke() -> None:
    sc = scanner_mod.TokenLedgerScanner()
    snap = sc.snapshot(days=30)
    assert snap["ok"] is True
    s = snap["summary"]
    print(
        f"[OK] live smoke scan: today={s['today_human']}, 30d={s['period_human']}, "
        f"cache_hit={s['cache_hit_pct']}%, agents={len(snap['agents'])}, sessions={s['sessions']}"
    )


if __name__ == "__main__":
    check_manifest_and_locales()
    check_pricing()
    check_worktree_resolution()
    check_synthetic_scanner()
    check_live_smoke()
    print("ALL CHECKS PASSED")
