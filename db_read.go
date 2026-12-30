package main

import (
	"database/sql"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

func openSQLiteRO(path string) (*sql.DB, error) {
	esc := strings.ReplaceAll(strings.ReplaceAll(path, "?", "%3F"), "#", "%23")
	dsn := "file:" + esc + "?mode=ro&_pragma=busy_timeout(500)"
	return sql.Open("sqlite", dsn)
}

func queryMaps(db *sql.DB, query string, args ...any) ([]map[string]any, error) {
	rows, err := db.Query(query, args...)
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	cols, err := rows.Columns()
	if err != nil {
		return nil, err
	}
	out := []map[string]any{}
	for rows.Next() {
		vals := make([]any, len(cols))
		ptrs := make([]any, len(cols))
		for i := range vals {
			ptrs[i] = &vals[i]
		}
		if err := rows.Scan(ptrs...); err != nil {
			return nil, err
		}
		m := map[string]any{}
		for i, c := range cols {
			v := vals[i]
			if b, ok := v.([]byte); ok {
				m[c] = string(b)
			} else {
				m[c] = v
			}
		}
		out = append(out, m)
	}
	return out, rows.Err()
}

func tableCols(db *sql.DB, table string) map[string]bool {
	// table is a fixed internal constant only
	cols := map[string]bool{}
	rows, err := db.Query("PRAGMA table_info(" + table + ")")
	if err != nil {
		return cols
	}
	defer func() { _ = rows.Close() }()
	for rows.Next() {
		var cid int
		var name, typ string
		var notNull int
		var dflt any
		var pk int
		if err := rows.Scan(&cid, &name, &typ, &notNull, &dflt, &pk); err == nil {
			cols[name] = true
		}
	}
	return cols
}

func dayNoonMS(day string) int64 {
	if len(day) >= 10 {
		if t, err := time.ParseInLocation("2006-01-02", day[:10], time.Local); err == nil {
			noon := time.Date(t.Year(), t.Month(), t.Day(), 12, 0, 0, 0, time.Local)
			return noon.UnixMilli()
		}
	}
	return time.Now().UnixMilli()
}

func discoverCindyDBs(home string) []string {
	out := []string{}
	seen := map[string]bool{}
	var roots []string
	if ov := strings.TrimSpace(os.Getenv("CINDY_HOME")); ov != "" {
		p := expandHomeOS(ov)
		if fi, err := os.Stat(p); err == nil && !fi.IsDir() {
			return []string{p}
		}
		roots = []string{p}
	} else {
		roots = []string{
			filepath.Join(home, "Library", "Application Support", "CindyGlobal"),
			filepath.Join(home, ".config", "CindyGlobal"),
			filepath.Join(home, ".local", "share", "CindyGlobal"),
		}
	}
	for _, root := range roots {
		matches, _ := filepath.Glob(filepath.Join(root, "cindy-*.db"))
		for _, cand := range matches {
			base := filepath.Base(cand)
			if strings.Contains(base, ".lock.") || strings.Contains(base, ".bak.") {
				continue
			}
			fi, err := os.Stat(cand)
			if err != nil || !fi.Mode().IsRegular() {
				continue
			}
			real := cand
			if r, err := filepath.EvalSymlinks(cand); err == nil {
				real = r
			}
			if !seen[real] {
				seen[real] = true
				out = append(out, cand)
			}
		}
	}
	return out
}

func expandHomeOS(p string) string {
	if p == "~" || strings.HasPrefix(p, "~/") {
		if h, err := os.UserHomeDir(); err == nil {
			if p == "~" {
				return h
			}
			return filepath.Join(h, p[2:])
		}
	}
	return p
}

func discoverHermesDBs(home string) []string {
	if ov := strings.TrimSpace(os.Getenv("HERMES_HOME")); ov != "" {
		p := expandHomeOS(ov)
		if fi, err := os.Stat(p); err == nil && !fi.IsDir() {
			return []string{p}
		}
		cand := filepath.Join(p, "state.db")
		if _, err := os.Stat(cand); err == nil {
			return []string{cand}
		}
		return nil
	}
	cand := filepath.Join(home, ".hermes", "state.db")
	if fi, err := os.Stat(cand); err == nil && !fi.IsDir() {
		return []string{cand}
	}
	return nil
}

func joinCSV(items []string) string { return strings.Join(items, ", ") }

func parseCindyDB(path string, cutoffSec float64) []usageRecord {
	db, err := openSQLiteRO(path)
	if err != nil {
		return nil
	}
	defer func() { _ = db.Close() }()
	cutoffMS := int64(cutoffSec * 1000)
	cutoffDay := dayStr(cutoffMS)
	todayStr := dayStr(time.Now().UnixMilli())

	sCols := tableCols(db, "sessions")
	if len(sCols) == 0 || !sCols["id"] {
		return nil
	}
	whereParts := []string{"1=1"}
	if sCols["status"] {
		whereParts[0] = "COALESCE(status, 'active') != 'deleted'"
	}
	if sCols["hidden_at"] {
		whereParts = append(whereParts, "hidden_at IS NULL")
	}
	tsExpr := "COALESCE(updated_at, created_at, 0)"
	if sCols["last_activity_at"] {
		tsExpr = "COALESCE(last_activity_at, updated_at, created_at, 0)"
	}
	selCols := []string{}
	for _, c := range []string{"id", "working_dir", "project_dir", "model", "created_at", "updated_at", "last_activity_at", "context_tokens"} {
		if sCols[c] {
			selCols = append(selCols, c)
		}
	}
	rows, err := queryMaps(db, "SELECT "+joinCSV(selCols)+" FROM sessions WHERE "+strings.Join(whereParts, " AND ")+" AND "+tsExpr+" >= ?", cutoffMS)
	if err != nil {
		return nil
	}
	type sessMeta struct {
		project, model string
		ts             int64
		contextTokens  int64
	}
	sessions := map[string]sessMeta{}
	for _, r := range rows {
		sid := anyToStr(r["id"])
		cwd := anyToStr(r["project_dir"])
		if cwd == "" {
			cwd = anyToStr(r["working_dir"])
		}
		var ts int64 = cutoffMS
		for _, k := range []string{"last_activity_at", "updated_at", "created_at"} {
			if v, ok := numF(r[k]); ok && v != 0 {
				ts = int64(v)
				break
			}
		}
		model := strVal(r["model"])
		if model == "" {
			model = "claude-sonnet-4"
		}
		sessions[sid] = sessMeta{project: projectFromCWD(cwd, "cindy"), model: prettyModel(model), ts: ts, contextTokens: int64ValAny(r["context_tokens"])}
	}

	usedSIDs := map[string]bool{}
	uCols := tableCols(db, "daily_session_usage")
	out := []usageRecord{}
	if len(uCols) > 0 && uCols["session_id"] && uCols["day"] {
		hasSplit := uCols["input_tokens"] && uCols["output_tokens"]
		hasCR := uCols["cache_read_tokens"]
		hasCW := uCols["cache_creation_tokens"]
		want := []string{"session_id", "day"}
		if hasSplit {
			want = append(want, "input_tokens", "output_tokens")
			if hasCR {
				want = append(want, "cache_read_tokens")
			}
			if hasCW {
				want = append(want, "cache_creation_tokens")
			}
		} else if uCols["tokens"] {
			want = append(want, "tokens")
		}
		if len(want) > 2 {
			urows, err := queryMaps(db, "SELECT "+joinCSV(want)+" FROM daily_session_usage WHERE day >= ?", cutoffDay)
			if err == nil {
				for _, ur := range urows {
					sid := anyToStr(ur["session_id"])
					meta, ok := sessions[sid]
					if !ok {
						continue
					}
					day := anyToStr(ur["day"])
					var inT, outT, crT, cwT int64
					if hasSplit {
						inT, outT = intOfMap(ur, "input_tokens"), intOfMap(ur, "output_tokens")
						if hasCR {
							crT = intOfMap(ur, "cache_read_tokens")
						}
						if hasCW {
							cwT = intOfMap(ur, "cache_creation_tokens")
						}
					} else {
						tot := intOfMap(ur, "tokens")
						inT = int64(float64(tot) * 0.75)
						outT = maxI64s(0, tot-inT)
					}
					if inT+outT+crT+cwT <= 0 {
						continue
					}
					usedSIDs[sid] = true
					ts := meta.ts
					if !(day == todayStr && dayStr(meta.ts) == todayStr) {
						ts = dayNoonMS(day)
					}
					out = append(out, makeRec(ts, "cindy", meta.model, meta.project, sid, inT, outT, crT, cwT))
				}
			}
		}
	}
	// Deterministic fallback order sorted by session id
	sids := make([]string, 0, len(sessions))
	for sid := range sessions {
		sids = append(sids, sid)
	}
	sortStrings(sids)
	for _, sid := range sids {
		meta := sessions[sid]
		if usedSIDs[sid] || meta.contextTokens <= 0 {
			continue
		}
		inT := int64(float64(meta.contextTokens) * 0.75)
		outT := maxI64s(0, meta.contextTokens-inT)
		out = append(out, makeRec(meta.ts, "cindy", meta.model, meta.project, sid, inT, outT, 0, 0))
	}
	return out
}

func parseHermesDB(path string, cutoffSec float64) []usageRecord {
	db, err := openSQLiteRO(path)
	if err != nil {
		return nil
	}
	defer func() { _ = db.Close() }()
	sCols := tableCols(db, "sessions")
	if len(sCols) == 0 || !sCols["id"] {
		return nil
	}
	want := []string{}
	for _, c := range []string{"id", "source", "model", "started_at", "ended_at", "last_activity_at", "input_tokens", "output_tokens", "cache_read_tokens", "cached_tokens", "cache_creation_tokens", "cwd"} {
		if sCols[c] {
			want = append(want, c)
		}
	}
	archClause := ""
	if sCols["archived"] {
		archClause = "COALESCE(archived, 0) = 0 AND "
	}
	rows, err := queryMaps(db, "SELECT "+joinCSV(want)+" FROM sessions WHERE "+archClause+"COALESCE(last_activity_at, ended_at, started_at, 0) >= ?", cutoffSec)
	if err != nil {
		return nil
	}
	mCols := tableCols(db, "messages")
	canMsgFallback := mCols["session_id"] && mCols["token_count"] && mCols["timestamp"]
	out := []usageRecord{}
	for _, r := range rows {
		sid := anyToStr(r["id"])
		cwd, source := anyToStr(r["cwd"]), anyToStr(r["source"])
		fb := source
		if fb == "" {
			fb = "hermes"
		}
		project := projectFromCWD(cwd, fb)
		model := strVal(r["model"])
		if model == "" {
			model = "claude-sonnet-4"
		}
		model = prettyModel(model)
		var tsRaw any = cutoffSec
		for _, k := range []string{"last_activity_at", "ended_at", "started_at"} {
			if v := r[k]; v != nil {
				tsRaw = v
				break
			}
		}
		ts := parseISOMS(tsRaw)
		inT, outT := intOfMap(r, "input_tokens"), intOfMap(r, "output_tokens")
		crT := intOfMap(r, "cache_read_tokens")
		if crT == 0 {
			crT = intOfMap(r, "cached_tokens")
		}
		cwT := intOfMap(r, "cache_creation_tokens")
		if inT+outT+crT+cwT > 0 {
			out = append(out, makeRec(ts, "hermes", model, project, sid, inT, outT, crT, cwT))
		} else if canMsgFallback {
			mrows, err := queryMaps(db, "SELECT COALESCE(SUM(token_count), 0) AS s, MAX(timestamp) AS mts FROM messages WHERE session_id = ? AND timestamp >= ?", sid, cutoffSec)
			var tot int64
			mts := ts
			if err == nil && len(mrows) > 0 {
				tot = intOfMap(mrows[0], "s")
				if t2 := parseISOMS(mrows[0]["mts"]); t2 > 0 {
					mts = t2
				}
			}
			if tot > 0 {
				mi := int64(float64(tot) * 0.75)
				mo := maxI64s(0, tot-mi)
				out = append(out, makeRec(mts, "hermes", model, project, sid, mi, mo, 0, 0))
			}
		}
	}
	return out
}

func int64ValAny(v any) int64 {
	if f, ok := numF(v); ok {
		return int64(f)
	}
	return 0
}

func anyToStr(v any) string {
	if v == nil {
		return ""
	}
	if s, ok := v.(string); ok {
		return s
	}
	if f, ok := v.(int64); ok {
		return itoa64(f)
	}
	return strVal(v)
}

func itoa64(n int64) string { return strconv.FormatInt(n, 10) }

func sortStrings(s []string) {
	for i := 1; i < len(s); i++ {
		for j := i; j > 0 && s[j] < s[j-1]; j-- {
			s[j], s[j-1] = s[j-1], s[j]
		}
	}
}
