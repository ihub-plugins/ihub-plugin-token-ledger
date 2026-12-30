package main

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
)

var agentLabels = map[string]string{
	"claude": "Claude Code", "codex": "Codex", "cindy": "Cindy", "hermes": "Hermes", "antigravity": "Antigravity",
	"dsh": "DSH", "gemini": "Gemini CLI", "qwen": "Qwen Code", "pi": "Pi", "omp": "omp", "copilot": "Copilot CLI",
}

type foundFile struct {
	Agent, Path, Proj string
}

type fileCacheEntry struct {
	sig  string
	recs []usageRecord
}

type tlScanner struct {
	mu        sync.Mutex
	fileCache map[string]fileCacheEntry
}

func newTLScanner() *tlScanner { return &tlScanner{fileCache: map[string]fileCacheEntry{}} }

var globalTLScanner = newTLScanner()

func expandHomeTL(p string) string { return expandHomeOS(p) }

func envDir(key, defaultPath string) string {
	if v := strings.TrimSpace(os.Getenv(key)); v != "" {
		return expandHomeTL(v)
	}
	return defaultPath
}

func (s *tlScanner) discoverFiles(cutoffSec float64) []foundFile {
	home, _ := os.UserHomeDir()
	found := []foundFile{}
	addGlob := func(agent, base, pattern string, projFn func(string) string) {
		full := filepath.Join(base, pattern)
		matches, err := filepath.Glob(full)
		if err != nil {
			return
		}
		for _, p := range matches {
			fi, err := os.Stat(p)
			if err != nil || !fi.Mode().IsRegular() {
				continue
			}
			if float64(fi.ModTime().UnixMilli())/1000.0 < cutoffSec {
				continue
			}
			proj := filepath.Base(filepath.Dir(p))
			if projFn != nil {
				proj = projFn(p)
			}
			found = append(found, foundFile{Agent: agent, Path: p, Proj: proj})
		}
	}

	claudeRoot := envDir("CLAUDE_CONFIG_DIR", filepath.Join(home, ".claude"))
	addGlob("claude", filepath.Join(claudeRoot, "projects"), "*/*.jsonl", func(p string) string {
		return claudeProjectName(filepath.Base(filepath.Dir(p)))
	})
	addGlob("claude", filepath.Join(claudeRoot, "projects"), "*/*/subagents/*.jsonl", func(p string) string {
		// parents[0]=subagents, parents[1]=session-dir, parents[2]=<proj> dir
		d := filepath.Dir(p)                                      // subagents (parents[0])
		d2 := filepath.Dir(d)                                     // session dir (parents[1])
		return claudeProjectName(filepath.Base(filepath.Dir(d2))) // parents[2]
	})

	codexRoot := envDir("CODEX_HOME", filepath.Join(home, ".codex"))
	addGlob("codex", filepath.Join(codexRoot, "sessions"), "*/*/*/rollout-*.jsonl", nil)

	agyRoot := envDir("ANTIGRAVITY_HOME", filepath.Join(home, ".gemini", "antigravity"))
	addGlob("antigravity", filepath.Join(agyRoot, "brain"), "*/.system_generated/logs/transcript.jsonl", nil)

	dshRoot := envDir("DSH_HOME", filepath.Join(home, ".dsh"))
	addGlob("dsh", filepath.Join(dshRoot, "sessions"), "*/*/session.v4.jsonl", nil)
	addGlob("dsh", filepath.Join(dshRoot, "sessions"), "*/*/session.v4.jsonl.zstd", nil)

	geminiRoot := envDir("GEMINI_HOME", filepath.Join(home, ".gemini"))
	addGlob("gemini", filepath.Join(geminiRoot, "tmp"), "*/chats/session-*.json", nil)
	qwenRoot := envDir("QWEN_HOME", filepath.Join(home, ".qwen"))
	addGlob("qwen", filepath.Join(qwenRoot, "tmp"), "*/chats/session-*.json", nil)

	piRoot := envDir("PI_CODING_AGENT_DIR", filepath.Join(home, ".pi", "agent"))
	addGlob("pi", filepath.Join(piRoot, "sessions"), "*/*.jsonl", nil)
	addGlob("omp", filepath.Join(home, ".omp", "agent"), "sessions/*/*.jsonl", nil)
	addGlob("copilot", filepath.Join(home, ".copilot"), "session-state/*/events.jsonl", nil)

	for _, db := range discoverCindyDBs(home) {
		found = append(found, foundFile{Agent: "cindy", Path: db, Proj: "cindy"})
	}
	for _, db := range discoverHermesDBs(home) {
		found = append(found, foundFile{Agent: "hermes", Path: db, Proj: "hermes"})
	}
	return found
}

func (s *tlScanner) loadRecords(maxDays int) []usageRecord {
	if maxDays < 90 {
		maxDays = 90
	}
	cutoffSec := float64(time.Now().Unix()) - float64(maxDays)*86400.0
	files := s.discoverFiles(cutoffSec)
	all := []usageRecord{}
	for _, f := range files {
		var sig string
		if st, err := os.Stat(f.Path); err == nil {
			sig = strconv.FormatInt(st.ModTime().UnixNano(), 10) + ":" + strconv.FormatInt(st.Size(), 10)
		}
		if f.Agent == "cindy" || f.Agent == "hermes" {
			if st, err := os.Stat(f.Path + "-wal"); err == nil {
				sig += ":wal" + strconv.FormatInt(st.ModTime().UnixNano(), 10) + ":" + strconv.FormatInt(st.Size(), 10)
			}
		}
		if sig == "" {
			continue
		}
		key := f.Agent + ":" + f.Path
		s.mu.Lock()
		ce, hit := s.fileCache[key]
		s.mu.Unlock()
		if hit && ce.sig == sig {
			all = append(all, ce.recs...)
			continue
		}
		var recs []usageRecord
		switch f.Agent {
		case "claude":
			recs = parseClaudeJSONL(f.Path, f.Proj)
		case "codex":
			recs = parseCodexJSONL(f.Path)
		case "antigravity":
			recs = parseAntigravityJSONL(f.Path)
		case "dsh":
			recs = parseDSHJSONL(f.Path)
		case "cindy":
			recs = parseCindyDB(f.Path, cutoffSec)
		case "hermes":
			recs = parseHermesDB(f.Path, cutoffSec)
		case "gemini", "qwen":
			recs = parseGeminiJSON(f.Path, f.Agent)
		default:
			recs = parseGenericJSONL(f.Path, f.Agent)
		}
		if recs == nil {
			recs = []usageRecord{}
		}
		s.mu.Lock()
		s.fileCache[key] = fileCacheEntry{sig: sig, recs: recs}
		s.mu.Unlock()
		all = append(all, recs...)
	}
	return all
}
