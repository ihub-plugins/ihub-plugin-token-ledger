package main

import (
	"encoding/json"
	"io"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	kit "ihub-plugin-token-ledger/kit"
)

var tlAssets = map[string]string{
	"style.css": "text/css; charset=utf-8",
	"charts.js": "text/javascript; charset=utf-8",
	"app.js":    "text/javascript; charset=utf-8",
}

func computeSnapshot(days int, agent, project string) map[string]any {
	return globalTLScanner.Snapshot(days, agent, project)
}

func NewHandler() http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /api/settings", func(w http.ResponseWriter, r *http.Request) {
		kit.WriteJSON(w, http.StatusOK, map[string]any{"ok": true, "settings": map[string]any{"ui_language": kit.ConfiguredLocale()}})
	})

	mux.HandleFunc("GET /tile/cells", func(w http.ResponseWriter, r *http.Request) {
		locale := kit.Locale(r)
		snap := computeSnapshot(14, "", "")
		s := snap["summary"].(map[string]any)
		opts := snap["options"].(ledgerOptions)
		cur, rate := opts.Currency, opts.USDCNY
		if rate <= 0 {
			rate = 7.25
		}
		var summary string
		if intOfMap(s, "period_tokens") > 0 {
			summary = tr(locale, "tile.summary", map[string]any{
				"today": s["today_human"], "hit": numFVal(s["cache_hit_pct"]), "tokens": s["today_tokens_human"],
			})
		} else {
			summary = tr(locale, "tile.empty", nil)
		}
		projects, _ := snap["projects"].([]map[string]any)
		detail := []kit.DetailItem{}
		heroItems := []map[string]any{}
		limit := minIntTL(4, len(projects))
		for i := 0; i < limit; i++ {
			p := projects[i]
			cost := formatUSD(numFVal(p["usd"]), cur, rate)
			tokensHuman := formatTokens(intOfMap(p, "tokens"))
			detail = append(detail, kit.DetailItem{Text: tr(locale, "tile.detail.row", map[string]any{
				"name": clipRunesTL(strVal(p["name"]), 20), "cost": cost, "tokens": tokensHuman,
			})})
			if i < 3 {
				heroItems = append(heroItems, map[string]any{"name": clipRunesTL(strVal(p["name"]), 22), "cost": cost})
			}
		}
		daily, _ := snap["daily"].([]map[string]any)
		series := []float64{}
		start := max(len(daily)-14, 0)
		for i := start; i < len(daily); i++ {
			series = append(series, numFVal(daily[i]["usd"]))
		}
		status := "ok"
		if numFVal(s["daily_budget_pct"]) >= 100.0 {
			status = "warn"
		}
		cell := kit.Cell{
			ID: "token-ledger.live", Title: tr(locale, "tile.title", nil), Zone: "status", Order: 56,
			Source: "token-ledger:live", StaleAfter: 120, Href: "/?tool=token-ledger", Status: status,
			Summary: clipRunesTL(summary, 80), UpdatedAt: time.Now().Unix(), Detail: detail,
			Blocks: []kit.Block{
				{Label: tr(locale, "tile.block.today", nil), Value: strVal(s["today_human"])},
				{Label: tr(locale, "tile.block.cache", nil), Value: numToStr(numFVal(s["cache_hit_pct"])) + "%"},
				{Label: tr(locale, "tile.block.saved", nil), Value: strVal(s["cache_saved_human"])},
			},
			Embed: &kit.CellEmbed{HTML: heroHTML, Data: map[string]any{
				"today": s["today_human"], "cache": s["cache_hit_pct"], "saved": s["cache_saved_human"],
				"series": series, "items": heroItems,
				"labels": map[string]any{
					"today": tr(locale, "hero.today", nil), "cache": tr(locale, "hero.cache", nil),
					"saved": tr(locale, "hero.saved", nil), "quiet": tr(locale, "hero.quiet", nil),
				},
			}},
		}
		kit.WriteJSON(w, http.StatusOK, map[string]any{"cells": []kit.Cell{cell}})
	})

	mux.HandleFunc("GET /api/token-ledger/snapshot", func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		days := 30
		if n, err := strconv.Atoi(strings.TrimSpace(q.Get("days"))); err == nil {
			days = n
		}
		kit.WriteJSON(w, http.StatusOK, computeSnapshot(days, q.Get("agent"), q.Get("project")))
	})

	mux.HandleFunc("GET /api/token-ledger/options", func(w http.ResponseWriter, r *http.Request) {
		kit.WriteJSON(w, http.StatusOK, map[string]any{
			"ok": true, "options": loadOptions(), "theme": hostThemeTL(), "path": optionsPath(),
		})
	})

	mux.HandleFunc("POST /api/token-ledger/options", func(w http.ResponseWriter, r *http.Request) {
		locale := kit.Locale(r)
		var body map[string]any
		if err := json.NewDecoder(io.LimitReader(r.Body, 64*1024)).Decode(&body); err != nil || body == nil {
			kit.WriteJSON(w, http.StatusBadRequest, map[string]any{"ok": false, "error": tr(locale, "err.bad_options", nil)})
			return
		}
		saved := saveOptions(body)
		kit.WriteJSON(w, http.StatusOK, map[string]any{"ok": true, "options": saved, "path": optionsPath()})
	})

	mux.HandleFunc("GET /api/token-ledger/assets/{name}", func(w http.ResponseWriter, r *http.Request) {
		locale := kit.Locale(r)
		name := r.PathValue("name")
		ct, ok := tlAssets[name]
		if !ok || strings.ContainsAny(name, `/\`) {
			kit.WriteJSON(w, http.StatusNotFound, map[string]any{"ok": false, "error": tr(locale, "err.not_found", map[string]any{"name": name})})
			return
		}
		dir := os.Getenv("IHUB_PLUGIN_DIR")
		if dir == "" {
			dir = "."
		}
		raw, err := os.ReadFile(filepath.Join(dir, "panel", name))
		if err != nil {
			kit.WriteJSON(w, http.StatusNotFound, map[string]any{"ok": false, "error": tr(locale, "err.not_found", map[string]any{"name": name})})
			return
		}
		w.Header().Set("Content-Type", ct)
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write(raw)
	})

	return mux
}

func minIntTL(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func numToStr(f float64) string {
	return strconv.FormatFloat(f, 'f', -1, 64)
}

func main() {
	if err := kit.Run("token-ledger", NewHandler()); err != nil {
		log.Fatal(err)
	}
}
