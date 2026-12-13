"""Model pricing table, cost/cache-savings math, and config helpers for token-ledger."""

from __future__ import annotations

import json
import os
import pathlib
from typing import Any

# USD per 1,000,000 tokens: (input, output, cache_read, cache_write)
_PRICING_RULES: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    # Anthropic Claude
    ("claude-opus-4", (15.0, 75.0, 1.5, 18.75)),
    ("claude-3-opus", (15.0, 75.0, 1.5, 18.75)),
    ("opus", (15.0, 75.0, 1.5, 18.75)),
    ("claude-sonnet-4", (3.0, 15.0, 0.30, 3.75)),
    ("claude-3-7-sonnet", (3.0, 15.0, 0.30, 3.75)),
    ("claude-3-5-sonnet", (3.0, 15.0, 0.30, 3.75)),
    ("sonnet", (3.0, 15.0, 0.30, 3.75)),
    ("claude-haiku-4", (0.80, 4.0, 0.08, 1.0)),
    ("claude-3-5-haiku", (0.80, 4.0, 0.08, 1.0)),
    ("haiku", (0.80, 4.0, 0.08, 1.0)),
    # OpenAI / Codex
    ("gpt-5-codex", (1.50, 10.0, 0.15, 1.50)),
    ("gpt-5-mini", (0.25, 2.0, 0.025, 0.25)),
    ("gpt-5", (1.25, 10.0, 0.125, 1.25)),
    ("o3-pro", (20.0, 80.0, 5.0, 20.0)),
    ("o3-mini", (1.10, 4.40, 0.55, 1.10)),
    ("o3", (2.0, 8.0, 0.50, 2.0)),
    ("o4-mini", (1.10, 4.40, 0.275, 1.10)),
    ("gpt-4.1-mini", (0.40, 1.60, 0.10, 0.40)),
    ("gpt-4.1", (2.0, 8.0, 0.50, 2.0)),
    ("gpt-4o-mini", (0.15, 0.60, 0.075, 0.15)),
    ("gpt-4o", (2.50, 10.0, 1.25, 2.50)),
    ("codex", (1.50, 10.0, 0.15, 1.50)),
    # Google Gemini
    ("gemini-2.5-pro", (1.25, 10.0, 0.3125, 1.25)),
    ("gemini-3", (1.25, 10.0, 0.3125, 1.25)),
    ("gemini-2.5-flash", (0.15, 0.60, 0.0375, 0.15)),
    ("gemini-2.0-flash", (0.10, 0.40, 0.025, 0.10)),
    ("gemini", (0.50, 2.0, 0.125, 0.50)),
    # DeepSeek / Qwen / Kimi / Grok
    ("deepseek-reasoner", (0.55, 2.19, 0.14, 0.55)),
    ("deepseek-r1", (0.55, 2.19, 0.14, 0.55)),
    ("deepseek", (0.27, 1.10, 0.07, 0.27)),
    ("qwen", (0.40, 1.20, 0.10, 0.40)),
    ("kimi", (0.60, 2.50, 0.15, 0.60)),
    ("grok", (3.0, 15.0, 0.75, 3.0)),
)

_DEFAULT_RATE = (2.0, 8.0, 0.25, 2.5)


def pricing_for_model(model: str) -> tuple[float, float, float, float]:
    low = (model or "").strip().lower()
    if not low:
        return _DEFAULT_RATE
    for needle, rates in _PRICING_RULES:
        if needle in low:
            return rates
    return _DEFAULT_RATE


def compute_cost(
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> tuple[float, float]:
    """Return (actual_usd, cache_saved_usd)."""
    r_in, r_out, r_cr, r_cw = pricing_for_model(model)
    in_tok = max(0, int(input_tokens))
    out_tok = max(0, int(output_tokens))
    cr_tok = max(0, int(cache_read_tokens))
    cw_tok = max(0, int(cache_write_tokens))

    actual = (
        in_tok * r_in
        + out_tok * r_out
        + cr_tok * r_cr
        + cw_tok * r_cw
    ) / 1_000_000.0
    saved = max(0.0, (r_in - r_cr) * cr_tok / 1_000_000.0)
    return actual, saved


def pretty_model(model: str) -> str:
    m = (model or "").strip()
    if not m:
        return "unknown"
    # Strip date suffixes like -20250514
    parts = m.split("-")
    if len(parts) > 2 and parts[-1].isdigit() and len(parts[-1]) == 8:
        m = "-".join(parts[:-1])
    return m


def format_tokens(n: int) -> str:
    val = max(0, int(n))
    if val >= 1_000_000_000:
        return f"{val / 1_000_000_000:.2f}B"
    if val >= 1_000_000:
        return f"{val / 1_000_000:.2f}M"
    if val >= 1_000:
        return f"{val / 1_000:.1f}K"
    return str(val)


def format_usd(amount: float, currency: str = "USD", usd_cny: float = 7.25) -> str:
    val = max(0.0, float(amount))
    if currency.upper() == "CNY":
        cny = val * usd_cny
        if cny < 0.01 and cny > 0:
            return "¥<0.01"
        return f"¥{cny:,.2f}"
    if val < 0.01 and val > 0:
        return "$<0.01"
    return f"${val:,.2f}"


# ---------------- Config & Host Theme ----------------


def config_dir() -> pathlib.Path:
    root = os.environ.get("IHUB_CONFIG_DIR") or str(pathlib.Path.home() / ".ihub")
    p = pathlib.Path(root).expanduser()
    p.mkdir(parents=True, exist_ok=True)
    return p


def config_path() -> pathlib.Path:
    return config_dir() / "token-ledger.json"


def default_options() -> dict[str, Any]:
    return {
        "currency": "USD",
        "usd_cny": 7.25,
        "daily_budget_usd": 20.0,
        "monthly_budget_usd": 300.0,
    }


def load_options() -> dict[str, Any]:
    opts = default_options()
    path = config_path()
    if not path.is_file():
        return opts
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for k in opts:
                if k in raw and raw[k] is not None:
                    opts[k] = raw[k]
    except Exception:
        pass
    return opts


def save_options(updates: dict[str, Any]) -> dict[str, Any]:
    opts = load_options()
    if "currency" in updates:
        c = str(updates["currency"]).upper()
        if c in ("USD", "CNY"):
            opts["currency"] = c
    if "usd_cny" in updates:
        opts["usd_cny"] = max(1.0, min(20.0, float(updates["usd_cny"])))
    if "daily_budget_usd" in updates:
        opts["daily_budget_usd"] = max(1.0, min(10000.0, float(updates["daily_budget_usd"])))
    if "monthly_budget_usd" in updates:
        opts["monthly_budget_usd"] = max(1.0, min(100000.0, float(updates["monthly_budget_usd"])))
    config_path().write_text(json.dumps(opts, ensure_ascii=False, indent=2), encoding="utf-8")
    return opts


def host_theme() -> str:
    settings_file = config_dir() / "settings.json"
    if not settings_file.is_file():
        return "dark"
    try:
        data = json.loads(settings_file.read_text(encoding="utf-8"))
        theme = str(data.get("theme") or data.get("ui_theme") or "dark").lower()
        return "light" if theme == "light" else "dark"
    except Exception:
        return "dark"
