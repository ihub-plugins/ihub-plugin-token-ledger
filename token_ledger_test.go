package main

import (
	"net/http"
	"net/http/httptest"

	"database/sql"
	"encoding/json"
	"github.com/klauspost/compress/zstd"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	_ "modernc.org/sqlite"
)

func TestPricingFormatAndCost(t *testing.T) {
	in, out, cr, cw := pricingForModel("claude-sonnet-4-20250514")
	if in != 3.0 || out != 15.0 || cr != 0.30 || cw != 3.75 {
		t.Fatalf("sonnet rate mismatch: %v %v %v %v", in, out, cr, cw)
	}
	usd, _ := computeCost("claude-sonnet-4", 1000000, 0, 1000000, 0)
	// 1M in * $3 + 1M cache_read * $0.3 = $3.30
	if absF(usd-3.30) > 1e-6 {
		t.Fatalf("cost math wrong: %v", usd)
	}
	if formatTokens(1234567) != "1.23M" || formatTokens(1200) != "1.2K" || formatUSD(1234.56, "USD", 7.25) != "$1,234.56" || formatUSD(0.001, "USD", 7.25) != "$<0.01" {
		t.Fatalf("format helpers mismatch")
	}
	if prettyModel("claude-sonnet-4-20250514") != "claude-sonnet-4" {
		t.Fatal("prettyModel date strip failed")
	}
}

func absF(f float64) float64 {
	if f < 0 {
		return -f
	}
	return f
}

func TestZstdDSHParsersAndHermesSQLite(t *testing.T) {
	tmp := t.TempDir()
	t.Setenv("IHUB_CONFIG_DIR", filepath.Join(tmp, "cfg"))

	// 1. DSH zstd parse using klauspost zstd encoder
	lines := `{"type":"session","id":"sess-1","cwd":"/tmp/proj-x"}` + "\n" +
		`{"type":"assistant/message","model":"deepseek-chat","usage":{"input_tokens":1000,"output_tokens":100,"prompt_cache_hit_tokens":400}}` + "\n" +
		`{"type":"assistant/message","model":"deepseek-chat","usage":{"prompt_tokens":1000,"output_tokens":100,"prompt_cache_hit_tokens":400}}` + "\n"
	// Compress with zstd binary via our decoder check: use zstd.NewWriter
	rawZstd := compressTestZstd(t, []byte(lines))
	zpath := filepath.Join(tmp, "session.v4.jsonl.zstd")
	if err := os.WriteFile(zpath, rawZstd, 0o644); err != nil {
		t.Fatal(err)
	}
	recs := parseDSHJSONL(zpath)
	if len(recs) != 2 || recs[0].CR != 400 || recs[0].Session != "sess-1" || recs[0].In != 1000 || recs[1].In != 600 {
		t.Fatalf("dsh zstd parse mismatch: %+v", recs)
	}

	// 2. Hermes SQLite fixture DB
	hdb := filepath.Join(tmp, "hermes", "state.db")
	_ = os.MkdirAll(filepath.Dir(hdb), 0o755)
	db, err := sql.Open("sqlite", hdb)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(`CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, model TEXT, started_at REAL, ended_at REAL, last_activity_at REAL, input_tokens INT, output_tokens INT, cache_read_tokens INT, cache_creation_tokens INT, cwd TEXT, archived INT);`)
	if err != nil {
		t.Fatal(err)
	}
	nowSec := float64(time.Now().Unix())
	_, err = db.Exec(`INSERT INTO sessions (id, source, model, started_at, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, cwd, archived) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)`,
		"s1", "cli", "gpt-5", nowSec-60, 1000, 200, 300, 50, tmp)
	if err != nil {
		t.Fatal(err)
	}
	_ = db.Close()

	hr := parseHermesDB(hdb, float64(time.Now().Unix())-86400)
	if len(hr) != 1 || hr[0].In != 1000 || hr[0].CR != 300 {
		t.Fatalf("hermes db parse mismatch: %+v", hr)
	}
}

func TestSnapshotWithIsolatedFiles(t *testing.T) {
	tmp := t.TempDir()
	cfgDir := filepath.Join(tmp, "ihubcfg")
	t.Setenv("IHUB_CONFIG_DIR", cfgDir)
	_ = os.MkdirAll(cfgDir, 0o755)

	// Isolate all agent roots into tmp so tests never read user's real logs
	claudeRoot := filepath.Join(tmp, "claude")
	t.Setenv("CLAUDE_CONFIG_DIR", claudeRoot)
	t.Setenv("CODEX_HOME", filepath.Join(tmp, "codex-none"))
	t.Setenv("ANTIGRAVITY_HOME", filepath.Join(tmp, "agy-none"))
	t.Setenv("DSH_HOME", filepath.Join(tmp, "dsh-none"))
	t.Setenv("GEMINI_HOME", filepath.Join(tmp, "gem-none"))
	t.Setenv("QWEN_HOME", filepath.Join(tmp, "qw-none"))
	t.Setenv("PI_CODING_AGENT_DIR", filepath.Join(tmp, "pi-none"))
	t.Setenv("CINDY_HOME", filepath.Join(tmp, "cindy-none"))
	t.Setenv("HERMES_HOME", filepath.Join(tmp, "hermes-none"))
	// Hide home ~/.omp & ~/.copilot by testing only parsing filtered agent claude? Better: create sample Claude jsonl under home-independent CLAUDE_CONFIG_DIR and filter agent=claude in Snapshot.
	projDir := filepath.Join(claudeRoot, "projects", "-Users-t-Projects-demo")
	_ = os.MkdirAll(projDir, 0o755)
	jl := `{"timestamp":"2026-12-30T01:00:00Z","cwd":"` + tmp + `","message":{"id":"m1","model":"claude-sonnet-4","usage":{"input_tokens":1000,"output_tokens":200,"cache_read_input_tokens":500,"cache_creation_input_tokens":100}}}` + "\n" +
		`{"timestamp":"2026-12-30T01:00:01Z","cwd":"` + tmp + `","message":{"id":"m1","model":"claude-sonnet-4","usage":{"input_tokens":1200,"output_tokens":250,"cache_read_input_tokens":500,"cache_creation_input_tokens":100}}}` + "\n"
	_ = os.WriteFile(filepath.Join(projDir, "s1.jsonl"), []byte(jl), 0o644)

	s := newTLScanner()
	snap := s.Snapshot(30, "claude", "")
	b, _ := json.Marshal(snap)
	if !strings.Contains(string(b), `"ok":true`) {
		t.Fatalf("snapshot marshal failed")
	}
	agents := snap["agents"].([]map[string]any)
	if len(agents) != 1 || agents[0]["id"] != "claude" {
		t.Fatalf("expected only claude agent in filtered snapshot, got %+v", agents)
	}
	// Dedup by message.id -> 1 record (second chunk wins: in=1200 out=250)
	summary := snap["summary"].(map[string]any)
	if intOfMap(summary, "out_tokens") != 250 {
		t.Fatalf("dedup should keep latest chunk (out=250), got %+v", summary)
	}

	mux := NewHandler()
	rec := testHTTPRequest(mux, "/tile/cells")
	if rec == "" || !strings.Contains(rec, `"token-ledger.live"`) {
		t.Fatalf("tile handler failed: %s", rec)
	}
}

func compressTestZstd(t *testing.T, data []byte) []byte {
	t.Helper()
	w, err := zstd.NewWriter(nil)
	if err != nil {
		t.Fatal(err)
	}
	defer w.Close()
	return w.EncodeAll(data, nil)
}

func testHTTPRequest(mux http.Handler, path string) string {
	req := httptest.NewRequest("GET", path, nil)
	req.Header.Set("X-IHub-Locale", "zh-CN")
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	return rec.Body.String()
}
