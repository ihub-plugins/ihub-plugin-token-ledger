"""Local coding-agent session scanner & token usage aggregator for token-ledger.

Reads local session files & read-only SQLite databases directly (zero network
calls, zero API keys) with mtime+size+WAL caching so repeated dashboard polls
stay fast.
Supports: Claude Code, Codex, Cindy, Hermes, Antigravity, DSH (DeepSeek
Harness), Gemini CLI, Qwen Code, Pi, omp, Copilot CLI.
"""

from __future__ import annotations

import collections
import datetime
import glob
import json
import os
import pathlib
import re
import sqlite3
import threading
import time
from typing import Any

import token_ledger_pricing as pricing

AGENT_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "cindy": "Cindy",
    "hermes": "Hermes",
    "antigravity": "Antigravity",
    "dsh": "DSH",
    "gemini": "Gemini CLI",
    "qwen": "Qwen Code",
    "pi": "Pi",
    "omp": "omp",
    "copilot": "Copilot CLI",
}


def _parse_iso_ms(val: Any) -> int:
    if isinstance(val, (int, float)):
        v = float(val)
        return int(v * 1000) if v < 1e12 else int(v)
    if not isinstance(val, str) or not val:
        return 0
    s = val.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _day_str(ts_ms: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts_ms / 1000.0))


_CWD_PROJECT_CACHE: dict[str, str] = {}
_HEX_ID_RE = re.compile(r"^[0-9a-f]{4,32}$", re.IGNORECASE)
_GENERIC_DIRS = frozenset({
    "", "/", "users", "home", "projects", "documents", "desktop", "downloads",
    "library", "application support", "tmp", "var", "private", "opt", "src",
})
_TOOL_WT_PARENTS = frozenset({
    ".claude", ".codex", ".cursor", ".git", ".conductor", ".cindy", ".hermes",
    "conductor", "cindy", "hermes", "claude", "codex", "cursor",
})


def _git_repo_name(path: pathlib.Path) -> str:
    """Walk up from an existing path to resolve the real git repository name (works for worktrees)."""
    try:
        cur = path if path.is_dir() else path.parent
    except OSError:
        return ""
    home = pathlib.Path.home()
    for _ in range(7):
        if cur == cur.parent or cur == home:
            break
        dot_git = cur / ".git"
        try:
            if dot_git.is_file():
                raw = dot_git.read_text(encoding="utf-8", errors="replace").strip()
                if raw.lower().startswith("gitdir:"):
                    gd_raw = raw.split(":", 1)[1].strip()
                    gd = pathlib.Path(gd_raw)
                    if not gd.is_absolute():
                        gd = (cur / gd).resolve()
                    else:
                        gd = gd.resolve()
                    # Prefer standard git worktree commondir pointer
                    commondir = gd / "commondir"
                    if commondir.is_file():
                        cd_raw = commondir.read_text(encoding="utf-8", errors="replace").strip()
                        common = (gd / cd_raw).resolve()
                        if common.name == ".git" and common.parent.name:
                            return common.parent.name
                    # Fallback: .../<repo>/.git/worktrees/<wt-name>
                    gparts = gd.parts
                    for idx, part in enumerate(gparts):
                        if part == "worktrees" and idx >= 2 and gparts[idx - 1] == ".git":
                            return gparts[idx - 2]
            elif dot_git.is_dir():
                if cur.name:
                    return cur.name
        except OSError:
            pass
        cur = cur.parent
    return ""


def _project_from_worktree_path(path: pathlib.Path) -> str:
    """Heuristic fallback for deleted/ephemeral worktree paths (Claude, Codex, Conductor, Cursor, git)."""
    parts = [p for p in path.parts if p and p != "/"]
    if not parts:
        return ""
    for i, part in enumerate(parts):
        low = part.lower()
        if low in ("worktrees", ".worktrees", "workspaces"):
            after = parts[i + 1 :]
            prev = parts[i - 1].lower() if i >= 1 else ""
            if prev in _TOOL_WT_PARENTS:
                # Case 1: .../<repo>/.claude/worktrees/<wt-name>
                if i >= 2 and parts[i - 2].lower() not in _GENERIC_DIRS and len(after) <= 1:
                    return parts[i - 2]
                # Case 2: ~/.codex/worktrees/<hex-id>/<repo> or ~/conductor/workspaces/<repo>/<wt-name>
                if len(after) >= 2:
                    if _HEX_ID_RE.match(after[0]):
                        return after[1]
                    return after[0]
                if i >= 2 and parts[i - 2].lower() not in _GENERIC_DIRS:
                    return parts[i - 2]
            else:
                # Case 3: .../<repo>/.worktrees/<wt-name> or .../<repo>/worktrees/<wt-name>
                if i >= 1 and prev not in _GENERIC_DIRS:
                    return parts[i - 1]
                if len(after) >= 2:
                    return after[1] if _HEX_ID_RE.match(after[0]) else after[0]
    # Case 4: .../<repo>-worktrees/<wt-name>
    if len(parts) >= 2:
        parent_low = parts[-2].lower()
        for suffix in ("-worktrees", "_worktrees", "-worktree", "_worktree"):
            if parent_low.endswith(suffix) and len(parts[-2]) > len(suffix):
                return parts[-2][: -len(suffix)]
    return ""


def _project_from_cwd(cwd: str, fallback: str = "workspace") -> str:
    c = (cwd or "").strip().rstrip("/")
    if not c:
        return fallback
    cached = _CWD_PROJECT_CACHE.get(c)
    if cached:
        return cached
    p = pathlib.Path(c).expanduser()
    resolved = ""
    try:
        if p.exists():
            resolved = _git_repo_name(p)
    except OSError:
        pass
    if not resolved:
        resolved = _project_from_worktree_path(p)
    if not resolved:
        resolved = p.name or fallback
    if len(_CWD_PROJECT_CACHE) > 2048:
        _CWD_PROJECT_CACHE.clear()
    _CWD_PROJECT_CACHE[c] = resolved
    return resolved


def _claude_project_name(folder_name: str) -> str:
    # Claude encodes /Users/foo/Projects/bar/.claude/worktrees/humble-leakey as
    # -Users-foo-Projects-bar--claude-worktrees-humble-leakey
    s = folder_name
    for marker in ("--claude-worktrees-", "-claude-worktrees-", "--worktrees-", "-worktrees-"):
        idx = s.lower().find(marker)
        if idx > 0:
            s = s[:idx]
            break
    parts = [p for p in s.split("-") if p]
    if not parts:
        return "workspace"
    return parts[-1]


# ---------------- Individual Agent Parsers ----------------


def _parse_claude_jsonl(path: pathlib.Path, project_fallback: str) -> list[dict[str, Any]]:
    # Deduplicate by message.id (streaming chunks emit multiple usage updates per message)
    by_msg: dict[str, dict[str, Any]] = {}
    cwd_seen = ""
    fallback_idx = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or '"usage"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue
                if ev.get("cwd"):
                    cwd_seen = str(ev["cwd"])
                msg = ev.get("message")
                if not isinstance(msg, dict):
                    continue
                u = msg.get("usage")
                if not isinstance(u, dict):
                    continue
                in_t = int(u.get("input_tokens") or 0)
                out_t = int(u.get("output_tokens") or 0)
                cr_t = int(u.get("cache_read_input_tokens") or 0)
                cw_t = int(u.get("cache_creation_input_tokens") or 0)
                if (in_t + out_t + cr_t + cw_t) <= 0:
                    continue
                ts = _parse_iso_ms(ev.get("timestamp")) or int(path.stat().st_mtime * 1000)
                model = pricing.pretty_model(str(msg.get("model") or "claude-sonnet-4"))
                mid = str(msg.get("id") or f"row-{fallback_idx}")
                fallback_idx += 1
                by_msg[mid] = {
                    "ts": ts,
                    "agent": "claude",
                    "model": model,
                    "project": _project_from_cwd(cwd_seen, project_fallback),
                    "session": path.stem,
                    "in": in_t,
                    "out": out_t,
                    "cr": cr_t,
                    "cw": cw_t,
                }
    except OSError:
        return []
    return list(by_msg.values())


def _parse_codex_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    cwd_seen = ""
    model_seen = "gpt-5-codex"
    prev_total = (0, 0, 0)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue
                payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
                if payload.get("cwd"):
                    cwd_seen = str(payload["cwd"])
                if payload.get("model"):
                    model_seen = pricing.pretty_model(str(payload["model"]))
                info = payload.get("info") if isinstance(payload.get("info"), dict) else None
                if not info:
                    continue
                last = info.get("last_token_usage")
                total = info.get("total_token_usage")
                in_t = out_t = cr_t = 0
                if isinstance(last, dict):
                    in_t = int(last.get("input_tokens") or 0)
                    cr_t = int(last.get("cached_input_tokens") or 0)
                    out_t = int(last.get("output_tokens") or 0) + int(last.get("reasoning_output_tokens") or 0)
                    # OpenAI input_tokens includes cached_input_tokens
                    in_t = max(0, in_t - cr_t)
                elif isinstance(total, dict):
                    ti = int(total.get("input_tokens") or 0)
                    tcr = int(total.get("cached_input_tokens") or 0)
                    to = int(total.get("output_tokens") or 0)
                    di = max(0, ti - prev_total[0])
                    dcr = max(0, tcr - prev_total[1])
                    do = max(0, to - prev_total[2])
                    prev_total = (ti, tcr, to)
                    in_t = max(0, di - dcr)
                    cr_t = dcr
                    out_t = do
                if (in_t + out_t + cr_t) <= 0:
                    continue
                ts = _parse_iso_ms(ev.get("timestamp")) or int(path.stat().st_mtime * 1000)
                records.append({
                    "ts": ts,
                    "agent": "codex",
                    "model": model_seen,
                    "project": _project_from_cwd(cwd_seen, "codex"),
                    "session": path.stem,
                    "in": in_t,
                    "out": out_t,
                    "cr": cr_t,
                    "cw": 0,
                })
    except OSError:
        return []
    return records


def _parse_gemini_json(path: pathlib.Path, agent: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    msgs = data.get("messages")
    if not isinstance(msgs, list):
        return []
    proj = path.parent.parent.name[:16] if path.parent.parent else agent
    default_ts = int(path.stat().st_mtime * 1000)
    for m in msgs:
        if not isinstance(m, dict):
            continue
        tok = m.get("tokens")
        if not isinstance(tok, dict):
            continue
        in_t = int(tok.get("input") or 0)
        cr_t = int(tok.get("cached") or 0)
        out_t = int(tok.get("output") or 0) + int(tok.get("thoughts") or 0)
        in_t = max(0, in_t - cr_t)
        if (in_t + out_t + cr_t) <= 0:
            continue
        ts = _parse_iso_ms(m.get("timestamp")) or default_ts
        model = pricing.pretty_model(str(m.get("model") or ("gemini-2.5-pro" if agent == "gemini" else "qwen")))
        records.append({
            "ts": ts,
            "agent": agent,
            "model": model,
            "project": proj,
            "session": path.stem,
            "in": in_t,
            "out": out_t,
            "cr": cr_t,
            "cw": 0,
        })
    return records


def _parse_generic_jsonl(path: pathlib.Path, agent: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    default_ts = int(path.stat().st_mtime * 1000)
    proj = path.parent.name or agent
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if not isinstance(ev, dict):
                    continue
                u = ev.get("usage")
                if not isinstance(u, dict) and isinstance(ev.get("message"), dict):
                    u = ev["message"].get("usage")
                if not isinstance(u, dict):
                    continue
                in_t = int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
                out_t = int(u.get("output_tokens") or u.get("completion_tokens") or 0)
                cr_t = int(u.get("cache_read_input_tokens") or u.get("cached_tokens") or 0)
                cw_t = int(u.get("cache_creation_input_tokens") or 0)
                if (in_t + out_t + cr_t + cw_t) <= 0:
                    continue
                ts = _parse_iso_ms(ev.get("timestamp") or ev.get("ts")) or default_ts
                model = pricing.pretty_model(str(ev.get("model") or agent))
                records.append({
                    "ts": ts,
                    "agent": agent,
                    "model": model,
                    "project": proj,
                    "session": path.stem,
                    "in": in_t,
                    "out": out_t,
                    "cr": cr_t,
                    "cw": cw_t,
                })
    except OSError:
        return []
    return records


def _decompress_zstd(path: pathlib.Path) -> str:
    raw = path.read_bytes()
    try:
        from compression import zstd as _stdlib_zstd  # Python 3.14+
        return _stdlib_zstd.decompress(raw).decode("utf-8", errors="replace")
    except ImportError:
        pass
    try:
        import zstandard  # optional third-party package
        return zstandard.ZstdDecompressor().decompress(raw).decode("utf-8", errors="replace")
    except ImportError:
        return ""


def _clean_agy_arg(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            parsed = json.loads(s)
            if isinstance(parsed, str):
                return parsed
        except Exception:
            return s[1:-1]
    return s


def _parse_antigravity_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    """Parse Antigravity transcript.jsonl (PLANNER_RESPONSE token telemetry)."""
    records: list[dict[str, Any]] = []
    # .../<conversation-id>/.system_generated/logs/transcript.jsonl
    session_id = path.parents[2].name if len(path.parents) >= 3 else path.stem
    project_seen = ""
    default_ts = int(path.stat().st_mtime * 1000)
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or '"PLANNER_RESPONSE"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if not isinstance(ev, dict) or ev.get("type") != "PLANNER_RESPONSE":
                    continue
                if not project_seen:
                    tcalls = ev.get("tool_calls")
                    if isinstance(tcalls, list):
                        for tc in tcalls:
                            if not isinstance(tc, dict) or not isinstance(tc.get("args"), dict):
                                continue
                            args = tc["args"]
                            for k in ("Path", "Cwd", "path", "cwd"):
                                cand = _clean_agy_arg(args.get(k))
                                if cand.startswith("/") and "/.gemini/antigravity/" not in cand:
                                    parts = [p for p in cand.split("/") if p]
                                    if len(parts) >= 3:
                                        parent = cand.rsplit("/", 1)[0] if "." in parts[-1] else cand
                                        project_seen = _project_from_cwd(parent, "antigravity")
                                        break
                            if project_seen:
                                break
                in_t = int(ev.get("input_tokens") or 0)
                out_t = int(ev.get("output_tokens") or 0)
                cr_t = int(ev.get("cache_read_tokens") or 0)
                cw_t = int(ev.get("cache_creation_tokens") or ev.get("cache_write_tokens") or 0)
                if (in_t + out_t + cr_t + cw_t) <= 0:
                    continue
                ts = _parse_iso_ms(ev.get("created_at")) or default_ts
                model = pricing.pretty_model(str(ev.get("model") or "gemini-2.5-pro"))
                records.append({
                    "ts": ts,
                    "agent": "antigravity",
                    "model": model,
                    "project": project_seen or "antigravity",
                    "session": session_id,
                    "in": in_t,
                    "out": out_t,
                    "cr": cr_t,
                    "cw": cw_t,
                })
    except OSError:
        return []
    if project_seen:
        for r in records:
            if r["project"] == "antigravity":
                r["project"] = project_seen
    return records


def _extract_dsh_usage(ev: dict[str, Any]) -> dict[str, Any] | None:
    data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
    for cand in (
        data.get("usage"),
        data.get("tokenUsage"),
        (data.get("message") or {}).get("usage") if isinstance(data.get("message"), dict) else None,
        ev.get("usage"),
    ):
        if isinstance(cand, dict):
            return cand
    return None


def _parse_dsh_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    """Parse DeepSeek Harness (DSH) session.v4.jsonl or .jsonl.zstd."""
    records: list[dict[str, Any]] = []
    default_ts = int(path.stat().st_mtime * 1000)
    session_id = path.parent.name or path.stem
    cwd_seen = ""
    model_seen = "deepseek-chat"
    try:
        if path.name.endswith(".zstd"):
            if path.stat().st_size > 16 * 1024 * 1024:
                return []
            text = _decompress_zstd(path)
            if not text:
                return []
            lines = text.splitlines()
        else:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    for line in lines:
        line = line.strip()
        if not line or line[0] != "{":
            continue
        try:
            ev = json.loads(line)
        except Exception:
            continue
        if not isinstance(ev, dict):
            continue
        dtype = str(ev.get("type") or "")
        data = ev.get("data") if isinstance(ev.get("data"), dict) else {}
        if dtype == "session":
            if ev.get("id"):
                session_id = str(ev["id"])
            if ev.get("cwd"):
                cwd_seen = str(ev["cwd"])
        elif dtype == "working-directory/change":
            cwd = data.get("cwd") or data.get("to")
            if cwd:
                cwd_seen = str(cwd)
        elif dtype == "model/selection":
            if data.get("model"):
                model_seen = pricing.pretty_model(str(data["model"]))
        if data.get("model") and dtype != "model/selection":
            model_seen = pricing.pretty_model(str(data["model"]))

        u = _extract_dsh_usage(ev)
        if not u:
            continue
        ptd = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
        ctd = u.get("completion_tokens_details") if isinstance(u.get("completion_tokens_details"), dict) else {}
        cr_t = int(
            u.get("prompt_cache_hit_tokens")
            or u.get("cache_read_input_tokens")
            or u.get("cached_tokens")
            or u.get("cacheReadTokens")
            or ptd.get("cached_tokens")
            or 0
        )
        cw_t = int(u.get("cache_creation_input_tokens") or u.get("cacheWriteTokens") or 0)
        if u.get("prompt_cache_miss_tokens") is not None:
            in_t = int(u.get("prompt_cache_miss_tokens") or 0)
        else:
            raw_in = int(u.get("input_tokens") or u.get("prompt_tokens") or u.get("inputTokens") or 0)
            in_t = max(0, raw_in - cr_t) if ("prompt_tokens" in u or "cached_tokens" in ptd) else raw_in
        out_t = int(u.get("output_tokens") or u.get("completion_tokens") or u.get("outputTokens") or 0)
        if "reasoning_tokens" in u and out_t == 0:
            out_t += int(u.get("reasoning_tokens") or 0)
        elif "reasoning_tokens" in ctd and out_t == 0:
            out_t += int(ctd.get("reasoning_tokens") or 0)
        if (in_t + out_t + cr_t + cw_t) <= 0:
            continue
        ts = _parse_iso_ms(ev.get("time") or ev.get("timestamp") or ev.get("createdAt")) or default_ts
        records.append({
            "ts": ts,
            "agent": "dsh",
            "model": model_seen,
            "project": _project_from_cwd(cwd_seen, "dsh"),
            "session": session_id,
            "in": in_t,
            "out": out_t,
            "cr": cr_t,
            "cw": cw_t,
        })
    return records


# ---------------- Read-Only SQLite Parsers (Cindy & Hermes) ----------------


def _connect_ro(path: pathlib.Path) -> sqlite3.Connection:
    uri_path = str(path).replace("?", "%3F").replace("#", "%23")
    conn = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True, timeout=0.5)
    conn.row_factory = sqlite3.Row
    return conn


def _sqlite_sig(path: pathlib.Path) -> tuple[int, int, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    wal_mtime = wal_size = 0
    wal = pathlib.Path(str(path) + "-wal")
    try:
        wst = wal.stat()
        wal_mtime = wst.st_mtime_ns
        wal_size = wst.st_size
    except OSError:
        pass
    return (st.st_mtime_ns, st.st_size, wal_mtime, wal_size)


def _table_columns(cur: sqlite3.Cursor, table: str) -> set[str]:
    try:
        return {str(r[1]) for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.Error:
        return set()


def _day_noon_ms(day_str: str) -> int:
    try:
        dt = datetime.datetime.strptime(day_str[:10], "%Y-%m-%d").replace(hour=12, minute=0, second=0)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return int(time.time() * 1000)


def _discover_cindy_dbs(home: pathlib.Path) -> list[pathlib.Path]:
    override = (os.environ.get("CINDY_HOME") or "").strip()
    if override:
        # Exclusive, like ``HERMES_HOME``: a caller that names a root means "read only this one", so a
        # test or an acceptance run never picks up the live database next to it.
        p = pathlib.Path(override).expanduser()
        if p.is_file():
            return [p]
        roots: list[pathlib.Path] = [p]
    else:
        roots = [
            home / "Library" / "Application Support" / "CindyGlobal",
            home / ".config" / "CindyGlobal",
            home / ".local" / "share" / "CindyGlobal",
        ]
    found: list[pathlib.Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for cand in sorted(glob.glob(str(root / "cindy-*.db"))):
            base = os.path.basename(cand)
            if ".lock." in base or ".bak." in base:
                continue
            real = os.path.realpath(cand)
            if real not in seen and os.path.isfile(cand):
                seen.add(real)
                found.append(pathlib.Path(cand))
    return found


def _discover_hermes_dbs(home: pathlib.Path) -> list[pathlib.Path]:
    override = (os.environ.get("HERMES_HOME") or "").strip()
    if override:
        p = pathlib.Path(override).expanduser()
        if p.is_file():
            return [p]
        cand = p / "state.db"
        return [cand] if cand.is_file() else []
    cand = home / ".hermes" / "state.db"
    return [cand] if cand.is_file() else []


def _parse_cindy_db(path: pathlib.Path, cutoff_sec: float) -> list[dict[str, Any]]:
    """Read token usage from a Cindy SQLite DB (read-only URI mode)."""
    records: list[dict[str, Any]] = []
    cutoff_ms = int(cutoff_sec * 1000)
    cutoff_day = _day_str(cutoff_ms)
    today_str = _day_str(int(time.time() * 1000))
    try:
        conn = _connect_ro(path)
    except sqlite3.Error:
        return []
    try:
        cur = conn.cursor()
        s_cols = _table_columns(cur, "sessions")
        if not s_cols or "id" not in s_cols:
            return []
        where_parts = ["COALESCE(status, 'active') != 'deleted'"] if "status" in s_cols else ["1=1"]
        if "hidden_at" in s_cols:
            where_parts.append("hidden_at IS NULL")
        ts_expr = "COALESCE(last_activity_at, updated_at, created_at, 0)" if "last_activity_at" in s_cols else "COALESCE(updated_at, created_at, 0)"
        sel_cols = [c for c in ("id", "working_dir", "project_dir", "model", "created_at", "updated_at", "last_activity_at", "context_tokens") if c in s_cols]
        rows = cur.execute(
            f"SELECT {', '.join(sel_cols)} FROM sessions WHERE {' AND '.join(where_parts)} AND {ts_expr} >= ?",
            (cutoff_ms,),
        ).fetchall()
        sessions: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            sid = str(d["id"])
            cwd = str(d.get("project_dir") or d.get("working_dir") or "")
            ts = int(d.get("last_activity_at") or d.get("updated_at") or d.get("created_at") or cutoff_ms)
            sessions[sid] = {
                "project": _project_from_cwd(cwd, "cindy"),
                "model": pricing.pretty_model(str(d.get("model") or "claude-sonnet-4")),
                "ts": ts,
                "context_tokens": int(d.get("context_tokens") or 0),
            }

        used_sids: set[str] = set()
        u_cols = _table_columns(cur, "daily_session_usage")
        if u_cols and {"session_id", "day"}.issubset(u_cols):
            has_split = {"input_tokens", "output_tokens"}.issubset(u_cols)
            has_cr = "cache_read_tokens" in u_cols
            has_cw = "cache_creation_tokens" in u_cols
            want = ["session_id", "day"]
            if has_split:
                want.extend(["input_tokens", "output_tokens"])
                if has_cr:
                    want.append("cache_read_tokens")
                if has_cw:
                    want.append("cache_creation_tokens")
            elif "tokens" in u_cols:
                want.append("tokens")
            if len(want) > 2:
                for urow in cur.execute(
                    f"SELECT {', '.join(want)} FROM daily_session_usage WHERE day >= ?",
                    (cutoff_day,),
                ):
                    sid = str(urow["session_id"])
                    meta = sessions.get(sid)
                    if not meta:
                        continue
                    day = str(urow["day"])
                    if has_split:
                        in_t = int(urow["input_tokens"] or 0)
                        out_t = int(urow["output_tokens"] or 0)
                        cr_t = int(urow["cache_read_tokens"] or 0) if has_cr else 0
                        cw_t = int(urow["cache_creation_tokens"] or 0) if has_cw else 0
                    else:
                        tot = int(urow["tokens"] or 0)
                        in_t = int(tot * 0.75)
                        out_t = max(0, tot - in_t)
                        cr_t = cw_t = 0
                    if (in_t + out_t + cr_t + cw_t) <= 0:
                        continue
                    used_sids.add(sid)
                    ts = meta["ts"] if (day == today_str and _day_str(meta["ts"]) == today_str) else _day_noon_ms(day)
                    records.append({
                        "ts": ts,
                        "agent": "cindy",
                        "model": meta["model"],
                        "project": meta["project"],
                        "session": sid,
                        "in": in_t,
                        "out": out_t,
                        "cr": cr_t,
                        "cw": cw_t,
                    })

        # Fallback to sessions.context_tokens if daily_session_usage had no entry for a session
        for sid, meta in sessions.items():
            if sid in used_sids or meta["context_tokens"] <= 0:
                continue
            tot = meta["context_tokens"]
            in_t = int(tot * 0.75)
            out_t = max(0, tot - in_t)
            records.append({
                "ts": meta["ts"],
                "agent": "cindy",
                "model": meta["model"],
                "project": meta["project"],
                "session": sid,
                "in": in_t,
                "out": out_t,
                "cr": 0,
                "cw": 0,
            })
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return records


def _parse_hermes_db(path: pathlib.Path, cutoff_sec: float) -> list[dict[str, Any]]:
    """Read token usage from Hermes Agent's state.db (read-only URI mode)."""
    records: list[dict[str, Any]] = []
    try:
        conn = _connect_ro(path)
    except sqlite3.Error:
        return []
    try:
        cur = conn.cursor()
        s_cols = _table_columns(cur, "sessions")
        if not s_cols or "id" not in s_cols:
            return []
        want = [c for c in (
            "id", "source", "model", "started_at", "ended_at", "last_activity_at",
            "input_tokens", "output_tokens", "cache_read_tokens", "cached_tokens",
            "cache_creation_tokens", "cwd",
        ) if c in s_cols]
        arch_clause = "COALESCE(archived, 0) = 0 AND " if "archived" in s_cols else ""
        ts_expr = "COALESCE(last_activity_at, ended_at, started_at, 0)"
        rows = cur.execute(
            f"SELECT {', '.join(want)} FROM sessions WHERE {arch_clause}{ts_expr} >= ?",
            (cutoff_sec,),
        ).fetchall()
        m_cols = _table_columns(cur, "messages")
        can_msg_fallback = {"session_id", "token_count", "timestamp"}.issubset(m_cols)

        for r in rows:
            d = dict(r)
            sid = str(d["id"])
            cwd = str(d.get("cwd") or "")
            source = str(d.get("source") or "")
            project = _project_from_cwd(cwd, source or "hermes")
            model = pricing.pretty_model(str(d.get("model") or "claude-sonnet-4"))
            ts_raw = d.get("last_activity_at") or d.get("ended_at") or d.get("started_at") or cutoff_sec
            ts = _parse_iso_ms(ts_raw)
            in_t = int(d.get("input_tokens") or 0)
            out_t = int(d.get("output_tokens") or 0)
            cr_t = int(d.get("cache_read_tokens") or d.get("cached_tokens") or 0)
            cw_t = int(d.get("cache_creation_tokens") or 0)
            if (in_t + out_t + cr_t + cw_t) > 0:
                records.append({
                    "ts": ts,
                    "agent": "hermes",
                    "model": model,
                    "project": project,
                    "session": sid,
                    "in": in_t,
                    "out": out_t,
                    "cr": cr_t,
                    "cw": cw_t,
                })
            elif can_msg_fallback:
                mrow = cur.execute(
                    "SELECT COALESCE(SUM(token_count), 0), MAX(timestamp) FROM messages WHERE session_id = ? AND timestamp >= ?",
                    (sid, cutoff_sec),
                ).fetchone()
                tot = int(mrow[0] or 0) if mrow else 0
                if tot > 0:
                    mts = _parse_iso_ms(mrow[1]) or ts
                    mi = int(tot * 0.75)
                    mo = max(0, tot - mi)
                    records.append({
                        "ts": mts,
                        "agent": "hermes",
                        "model": model,
                        "project": project,
                        "session": sid,
                        "in": mi,
                        "out": mo,
                        "cr": 0,
                        "cw": 0,
                    })
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return records


# ---------------- Main Scanner ----------------


class TokenLedgerScanner:
    """Discovers local coding agent session files & SQLite DBs, caches parsed records, and computes analytics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._file_cache: dict[str, tuple[Any, list[dict[str, Any]]]] = {}

    def _discover_files(self, cutoff_sec: float) -> list[tuple[str, pathlib.Path, str]]:
        home = pathlib.Path.home()
        found: list[tuple[str, pathlib.Path, str]] = []

        def _add_glob(agent: str, base: pathlib.Path, pattern: str, proj_fn=None) -> None:
            if not base.is_dir():
                return
            try:
                for p in base.glob(pattern):
                    if not p.is_file():
                        continue
                    try:
                        if p.stat().st_mtime < cutoff_sec:
                            continue
                    except OSError:
                        continue
                    proj = proj_fn(p) if proj_fn else p.parent.name
                    found.append((agent, p, proj))
            except OSError:
                pass

        # Claude Code
        claude_root = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or (home / ".claude")).expanduser()
        _add_glob("claude", claude_root / "projects", "*/*.jsonl", lambda p: _claude_project_name(p.parent.name))
        _add_glob("claude", claude_root / "projects", "*/*/subagents/*.jsonl", lambda p: _claude_project_name(p.parents[2].name))

        # Codex
        codex_root = pathlib.Path(os.environ.get("CODEX_HOME") or (home / ".codex")).expanduser()
        _add_glob("codex", codex_root / "sessions", "*/*/*/rollout-*.jsonl")

        # Antigravity
        agy_root = pathlib.Path(os.environ.get("ANTIGRAVITY_HOME") or (home / ".gemini" / "antigravity")).expanduser()
        _add_glob("antigravity", agy_root / "brain", "*/.system_generated/logs/transcript.jsonl")

        # DSH (DeepSeek Harness)
        dsh_root = pathlib.Path(os.environ.get("DSH_HOME") or (home / ".dsh")).expanduser()
        _add_glob("dsh", dsh_root / "sessions", "*/*/session.v4.jsonl")
        _add_glob("dsh", dsh_root / "sessions", "*/*/session.v4.jsonl.zstd")

        # Gemini CLI & Qwen Code
        gemini_root = pathlib.Path(os.environ.get("GEMINI_HOME") or (home / ".gemini")).expanduser()
        _add_glob("gemini", gemini_root / "tmp", "*/chats/session-*.json")
        qwen_root = pathlib.Path(os.environ.get("QWEN_HOME") or (home / ".qwen")).expanduser()
        _add_glob("qwen", qwen_root / "tmp", "*/chats/session-*.json")

        # Pi / omp / Copilot CLI
        pi_root = pathlib.Path(os.environ.get("PI_CODING_AGENT_DIR") or (home / ".pi" / "agent")).expanduser()
        _add_glob("pi", pi_root / "sessions", "*/*.jsonl")
        _add_glob("omp", home / ".omp" / "agent" / "sessions", "*/*.jsonl")
        _add_glob("copilot", home / ".copilot" / "session-state", "*/events.jsonl")

        # Cindy & Hermes (read-only SQLite)
        for db in _discover_cindy_dbs(home):
            found.append(("cindy", db, "cindy"))
        for db in _discover_hermes_dbs(home):
            found.append(("hermes", db, "hermes"))

        return found

    def _load_records(self, max_days: int) -> list[dict[str, Any]]:
        cutoff_sec = time.time() - max(90, max_days) * 86400
        files = self._discover_files(cutoff_sec)
        all_records: list[dict[str, Any]] = []

        for agent, path, proj_hint in files:
            key = f"{agent}:{path}"
            if agent in ("cindy", "hermes"):
                sig = _sqlite_sig(path)
                if sig is None:
                    continue
            else:
                try:
                    st = path.stat()
                    sig = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue

            with self._lock:
                cached = self._file_cache.get(key)
            if cached and cached[0] == sig:
                recs = cached[1]
            else:
                if agent == "claude":
                    recs = _parse_claude_jsonl(path, proj_hint)
                elif agent == "codex":
                    recs = _parse_codex_jsonl(path)
                elif agent == "antigravity":
                    recs = _parse_antigravity_jsonl(path)
                elif agent == "dsh":
                    recs = _parse_dsh_jsonl(path)
                elif agent == "cindy":
                    recs = _parse_cindy_db(path, cutoff_sec)
                elif agent == "hermes":
                    recs = _parse_hermes_db(path, cutoff_sec)
                elif agent in ("gemini", "qwen"):
                    recs = _parse_gemini_json(path, agent)
                else:
                    recs = _parse_generic_jsonl(path, agent)
                # Precompute costs once per cached file/DB
                for r in recs:
                    usd, saved = pricing.compute_cost(
                        r["model"],
                        input_tokens=r["in"],
                        output_tokens=r["out"],
                        cache_read_tokens=r["cr"],
                        cache_write_tokens=r["cw"],
                    )
                    r["usd"] = usd
                    r["saved"] = saved
                    r["total"] = r["in"] + r["out"] + r["cr"] + r["cw"]
                    r["day"] = _day_str(r["ts"])
                with self._lock:
                    self._file_cache[key] = (sig, recs)

            all_records.extend(recs)
        return all_records

    def snapshot(
        self,
        *,
        days: int = 30,
        agent_filter: str = "",
        project_filter: str = "",
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        opts = options or pricing.load_options()
        days = max(1, min(365, int(days)))
        now = datetime.datetime.now()
        today_str = now.strftime("%Y-%m-%d")
        today_start_ms = int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
        period_start_ms = int((now - datetime.timedelta(days=days)).timestamp() * 1000)
        heatmap_days = max(90, days)

        af = (agent_filter or "").strip().lower()
        pf = (project_filter or "").strip().lower()

        raw = self._load_records(heatmap_days)
        filtered = [
            r for r in raw
            if (not af or r["agent"].lower() == af)
            and (not pf or pf in r["project"].lower())
        ]

        # 90-day daily buckets (for heatmap + spline chart)
        daily_map: dict[str, dict[str, Any]] = {}
        for i in range(heatmap_days - 1, -1, -1):
            d = (now - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            daily_map[d] = {
                "date": d,
                "usd": 0.0,
                "saved_usd": 0.0,
                "tokens": 0,
                "sessions": set(),
                "models": collections.Counter(),
            }

        hourly_today = [{"hour": h, "usd": 0.0, "tokens": 0} for h in range(24)]

        # Period accumulators
        today_usd = today_saved = 0.0
        today_tokens = 0
        period_usd = period_saved = 0.0
        tot_in = tot_out = tot_cr = tot_cw = 0
        period_sessions: set[str] = set()

        by_agent: dict[str, dict[str, Any]] = {}
        by_model: dict[str, dict[str, Any]] = {}
        by_project: dict[str, dict[str, Any]] = {}
        by_session: dict[str, dict[str, Any]] = {}
        flow_am: collections.Counter[tuple[str, str]] = collections.Counter()
        flow_mp: collections.Counter[tuple[str, str]] = collections.Counter()

        for r in filtered:
            d_bucket = daily_map.get(r["day"])
            if d_bucket is not None:
                d_bucket["usd"] += r["usd"]
                d_bucket["saved_usd"] += r["saved"]
                d_bucket["tokens"] += r["total"]
                d_bucket["sessions"].add(r["session"])
                d_bucket["models"][r["model"]] += r["usd"]

            if r["ts"] >= today_start_ms:
                today_usd += r["usd"]
                today_saved += r["saved"]
                today_tokens += r["total"]
                hr = datetime.datetime.fromtimestamp(r["ts"] / 1000.0).hour
                hourly_today[hr]["usd"] += r["usd"]
                hourly_today[hr]["tokens"] += r["total"]

            if r["ts"] < period_start_ms:
                continue

            period_usd += r["usd"]
            period_saved += r["saved"]
            tot_in += r["in"]
            tot_out += r["out"]
            tot_cr += r["cr"]
            tot_cw += r["cw"]
            period_sessions.add(f"{r['agent']}:{r['session']}")

            for store, key in ((by_agent, r["agent"]), (by_model, r["model"]), (by_project, r["project"])):
                ent = store.get(key)
                if not ent:
                    ent = {
                        "id": key,
                        "name": AGENT_LABELS.get(key, key) if store is by_agent else key,
                        "usd": 0.0,
                        "saved_usd": 0.0,
                        "in": 0,
                        "out": 0,
                        "cr": 0,
                        "cw": 0,
                        "tokens": 0,
                        "sessions": set(),
                    }
                    store[key] = ent
                ent["usd"] += r["usd"]
                ent["saved_usd"] += r["saved"]
                ent["in"] += r["in"]
                ent["out"] += r["out"]
                ent["cr"] += r["cr"]
                ent["cw"] += r["cw"]
                ent["tokens"] += r["total"]
                ent["sessions"].add(r["session"])

            skey = f"{r['agent']}:{r['session']}"
            sent = by_session.get(skey)
            if not sent:
                sent = {
                    "id": r["session"],
                    "agent": r["agent"],
                    "agent_name": AGENT_LABELS.get(r["agent"], r["agent"]),
                    "model": r["model"],
                    "project": r["project"],
                    "last_ts": r["ts"],
                    "usd": 0.0,
                    "saved_usd": 0.0,
                    "in": 0,
                    "out": 0,
                    "cr": 0,
                    "cw": 0,
                    "tokens": 0,
                }
                by_session[skey] = sent
            sent["last_ts"] = max(sent["last_ts"], r["ts"])
            sent["model"] = r["model"]
            sent["usd"] += r["usd"]
            sent["saved_usd"] += r["saved"]
            sent["in"] += r["in"]
            sent["out"] += r["out"]
            sent["cr"] += r["cr"]
            sent["cw"] += r["cw"]
            sent["tokens"] += r["total"]

            flow_am[(AGENT_LABELS.get(r["agent"], r["agent"]), r["model"])] += r["usd"]
            flow_mp[(r["model"], r["project"])] += r["usd"]

        def _finalize_group(d: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
            rows = []
            for v in d.values():
                denom = v["in"] + v["cr"] + v["cw"]
                hit = round((v["cr"] / denom) * 100.0, 1) if denom > 0 else 0.0
                rows.append({
                    "id": v["id"],
                    "name": v["name"],
                    "usd": round(v["usd"], 4),
                    "saved_usd": round(v["saved_usd"], 4),
                    "tokens": v["tokens"],
                    "in": v["in"],
                    "out": v["out"],
                    "cr": v["cr"],
                    "cw": v["cw"],
                    "cache_hit_pct": hit,
                    "sessions": len(v["sessions"]),
                })
            rows.sort(key=lambda x: (-x["usd"], -x["tokens"]))
            return rows

        agents_list = _finalize_group(by_agent)
        models_list = _finalize_group(by_model)
        projects_list = _finalize_group(by_project)

        sessions_list = []
        for s in by_session.values():
            denom = s["in"] + s["cr"] + s["cw"]
            s["cache_hit_pct"] = round((s["cr"] / denom) * 100.0, 1) if denom > 0 else 0.0
            s["usd"] = round(s["usd"], 4)
            s["saved_usd"] = round(s["saved_usd"], 4)
            sessions_list.append(s)
        sessions_list.sort(key=lambda x: (-x["usd"], -x["last_ts"]))

        # Build clean Sankey graph (top 8 agents -> top 7 models -> top 7 projects)
        top_agents = {a["name"] for a in agents_list[:8]}
        top_models = {m["name"] for m in models_list[:7]}
        top_projects = {p["name"] for p in projects_list[:7]}
        sankey_links = []
        for (a, m), val in flow_am.most_common(24):
            if a in top_agents and m in top_models and val > 0.0001:
                sankey_links.append({"source": f"a:{a}", "target": f"m:{m}", "value": round(val, 4)})
        for (m, p), val in flow_mp.most_common(24):
            if m in top_models and p in top_projects and val > 0.0001:
                sankey_links.append({"source": f"m:{m}", "target": f"p:{p}", "value": round(val, 4)})

        daily_list = [
            {
                "date": v["date"],
                "usd": round(v["usd"], 4),
                "saved_usd": round(v["saved_usd"], 4),
                "tokens": v["tokens"],
                "sessions": len(v["sessions"]),
                "top_model": v["models"].most_common(1)[0][0] if v["models"] else "",
            }
            for v in daily_map.values()
        ]

        total_input_side = tot_in + tot_cr + tot_cw
        cache_hit_pct = round((tot_cr / total_input_side) * 100.0, 1) if total_input_side > 0 else 0.0
        hours_elapsed = max(0.5, now.hour + now.minute / 60.0)
        burn_rate_hr = round(today_usd / hours_elapsed, 4)

        cur = str(opts.get("currency") or "USD")
        rate = float(opts.get("usd_cny") or 7.25)

        return {
            "ok": True,
            "ts": int(time.time() * 1000),
            "days": days,
            "today_date": today_str,
            "theme": pricing.host_theme(),
            "options": opts,
            "summary": {
                "today_usd": round(today_usd, 4),
                "today_human": pricing.format_usd(today_usd, cur, rate),
                "today_tokens": today_tokens,
                "today_tokens_human": pricing.format_tokens(today_tokens),
                "period_usd": round(period_usd, 4),
                "period_human": pricing.format_usd(period_usd, cur, rate),
                "period_tokens": tot_in + tot_out + tot_cr + tot_cw,
                "period_tokens_human": pricing.format_tokens(tot_in + tot_out + tot_cr + tot_cw),
                "cache_hit_pct": cache_hit_pct,
                "cache_saved_usd": round(period_saved, 4),
                "cache_saved_human": pricing.format_usd(period_saved, cur, rate),
                "today_saved_usd": round(today_saved, 4),
                "sessions": len(period_sessions),
                "burn_rate_hr": burn_rate_hr,
                "daily_budget_pct": round(min(999.0, (today_usd / max(0.01, float(opts.get("daily_budget_usd") or 20.0))) * 100.0), 1),
                "in_tokens": tot_in,
                "out_tokens": tot_out,
                "cache_read_tokens": tot_cr,
                "cache_write_tokens": tot_cw,
            },
            "daily": daily_list,
            "hourly_today": [{"hour": h["hour"], "usd": round(h["usd"], 4), "tokens": h["tokens"]} for h in hourly_today],
            "agents": agents_list,
            "models": models_list,
            "projects": projects_list,
            "sankey": {
                "agents": [a["name"] for a in agents_list[:8]],
                "models": [m["name"] for m in models_list[:7]],
                "projects": [p["name"] for p in projects_list[:7]],
                "links": sankey_links,
            },
            "sessions": sessions_list[:30],
        }
