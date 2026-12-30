package main

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

type usageRecord struct {
	TS      int64   `json:"ts"`
	Agent   string  `json:"agent"`
	Model   string  `json:"model"`
	Project string  `json:"project"`
	Session string  `json:"session"`
	In      int64   `json:"in"`
	Out     int64   `json:"out"`
	CR      int64   `json:"cr"`
	CW      int64   `json:"cw"`
	USD     float64 `json:"usd"`
	Saved   float64 `json:"saved"`
	Total   int64   `json:"total"`
	Day     string  `json:"day"`
}

func parseISOMS(v any) int64 {
	if f, ok := numF(v); ok {
		if f < 1e12 {
			return int64(f * 1000.0)
		}
		return int64(f)
	}
	s := strings.TrimSpace(strVal(v))
	if s == "" {
		return 0
	}
	if strings.HasSuffix(s, "Z") {
		// time.RFC3339Nano handles Z directly
	}
	for _, layout := range []string{time.RFC3339Nano, time.RFC3339, "2006-01-02T15:04:05", "2006-01-02 15:04:05"} {
		if t, err := time.Parse(layout, s); err == nil {
			return t.UnixMilli()
		}
	}
	return 0
}

func dayStr(tsMS int64) string {
	return time.UnixMilli(tsMS).In(time.Local).Format("2006-01-02")
}

func fileMtimeMS(path string) int64 {
	if st, err := os.Stat(path); err == nil {
		return st.ModTime().UnixMilli()
	}
	return time.Now().UnixMilli()
}

func stemName(path string) string {
	b := filepath.Base(path)
	if i := strings.LastIndexByte(b, '.'); i > 0 {
		return b[:i]
	}
	return b
}

// ---------------- Project name heuristics ----------------

var (
	hexIDRe     = regexp.MustCompile(`(?i)^[0-9a-f]{4,32}$`)
	genericDirs = map[string]bool{
		"": true, "/": true, "users": true, "home": true, "projects": true, "documents": true, "desktop": true, "downloads": true,
		"library": true, "application support": true, "tmp": true, "var": true, "private": true, "opt": true, "src": true,
	}
	toolWTParents = map[string]bool{
		".claude": true, ".codex": true, ".cursor": true, ".git": true, ".conductor": true, ".cindy": true, ".hermes": true,
		"conductor": true, "cindy": true, "hermes": true, "claude": true, "codex": true, "cursor": true,
	}
	cwdCacheMu sync.Mutex
	cwdCache   = map[string]string{}
)

func gitRepoName(path string) string {
	cur := path
	if fi, err := os.Stat(cur); err != nil || !fi.IsDir() {
		cur = filepath.Dir(cur)
	}
	home, _ := os.UserHomeDir()
	for i := 0; i < 7; i++ {
		if cur == filepath.Dir(cur) || cur == home {
			break
		}
		dotGit := filepath.Join(cur, ".git")
		if fi, err := os.Stat(dotGit); err == nil {
			if fi.Mode().IsRegular() {
				if raw, err := os.ReadFile(dotGit); err == nil {
					s := strings.TrimSpace(string(raw))
					if strings.HasPrefix(strings.ToLower(s), "gitdir:") {
						gdRaw := strings.TrimSpace(s[strings.IndexByte(s, ':')+1:])
						gd := gdRaw
						if !filepath.IsAbs(gd) {
							gd = filepath.Join(cur, gdRaw)
						}
						if abs, err := filepath.EvalSymlinks(gd); err == nil {
							gd = abs
						}
						cdFile := filepath.Join(gd, "commondir")
						if data, err := os.ReadFile(cdFile); err == nil {
							common, _ := filepath.EvalSymlinks(filepath.Join(gd, strings.TrimSpace(string(data))))
							if filepath.Base(common) == ".git" && filepath.Base(filepath.Dir(common)) != "" {
								return filepath.Base(filepath.Dir(common))
							}
						}
						parts := strings.Split(filepath.ToSlash(gd), "/")
						for idx, part := range parts {
							if part == "worktrees" && idx >= 2 && parts[idx-1] == ".git" {
								return parts[idx-2]
							}
						}
					}
				}
			} else if fi.IsDir() {
				if b := filepath.Base(cur); b != "" {
					return b
				}
			}
		}
		cur = filepath.Dir(cur)
	}
	return ""
}

func pathPartsSlash(p string) []string {
	out := []string{}
	for _, part := range strings.Split(filepath.ToSlash(p), "/") {
		if part != "" {
			out = append(out, part)
		}
	}
	return out
}

func projectFromWorktreePath(p string) string {
	parts := pathPartsSlash(p)
	if len(parts) == 0 {
		return ""
	}
	for i, part := range parts {
		low := strings.ToLower(part)
		if low == "worktrees" || low == ".worktrees" || low == "workspaces" {
			after := parts[i+1:]
			prev := ""
			if i >= 1 {
				prev = strings.ToLower(parts[i-1])
			}
			if toolWTParents[prev] {
				if i >= 2 && !genericDirs[strings.ToLower(parts[i-2])] && len(after) <= 1 {
					return parts[i-2]
				}
				if len(after) >= 2 {
					if hexIDRe.MatchString(after[0]) {
						return after[1]
					}
					return after[0]
				}
				if i >= 2 && !genericDirs[strings.ToLower(parts[i-2])] {
					return parts[i-2]
				}
			} else {
				if i >= 1 && prev != "" && !genericDirs[prev] {
					return parts[i-1]
				}
				if len(after) >= 2 {
					if hexIDRe.MatchString(after[0]) {
						return after[1]
					}
					return after[0]
				}
			}
		}
	}
	if len(parts) >= 2 {
		parentLow := strings.ToLower(parts[len(parts)-2])
		for _, suffix := range []string{"-worktrees", "_worktrees", "-worktree", "_worktree"} {
			if strings.HasSuffix(parentLow, suffix) && len(parts[len(parts)-2]) > len(suffix) {
				p2 := parts[len(parts)-2]
				return p2[:len(p2)-len(suffix)]
			}
		}
	}
	return ""
}

func projectFromCWD(cwd, fallback string) string {
	c := strings.TrimRight(strings.TrimSpace(cwd), "/")
	if c == "" {
		return fallback
	}
	cwdCacheMu.Lock()
	if v := cwdCache[c]; v != "" {
		cwdCacheMu.Unlock()
		return v
	}
	cwdCacheMu.Unlock()
	expanded := c
	if strings.HasPrefix(expanded, "~/") {
		if h, err := os.UserHomeDir(); err == nil {
			expanded = filepath.Join(h, expanded[2:])
		}
	}
	resolved := ""
	if _, err := os.Stat(expanded); err == nil {
		resolved = gitRepoName(expanded)
	}
	if resolved == "" {
		resolved = projectFromWorktreePath(expanded)
	}
	if resolved == "" {
		resolved = filepath.Base(expanded)
		if resolved == "" || resolved == "/" {
			resolved = fallback
		}
	}
	cwdCacheMu.Lock()
	if len(cwdCache) > 2048 {
		cwdCache = map[string]string{}
	}
	cwdCache[c] = resolved
	cwdCacheMu.Unlock()
	return resolved
}

func claudeProjectName(folder string) string {
	s := folder
	low := strings.ToLower(s)
	for _, marker := range []string{"--claude-worktrees-", "-claude-worktrees-", "--worktrees-", "-worktrees-"} {
		if idx := strings.Index(low, marker); idx > 0 {
			s = s[:idx]
			break
		}
	}
	parts := []string{}
	for _, p := range strings.Split(s, "-") {
		if p != "" {
			parts = append(parts, p)
		}
	}
	if len(parts) == 0 {
		return "workspace"
	}
	return parts[len(parts)-1]
}

func makeRec(ts int64, agent, model, project, session string, in, out, cr, cw int64) usageRecord {
	usd, saved := computeCost(model, in, out, cr, cw)
	return usageRecord{
		TS: ts, Agent: agent, Model: model, Project: project, Session: session,
		In: in, Out: out, CR: cr, CW: cw, USD: usd, Saved: saved, Total: in + out + cr + cw, Day: dayStr(ts),
	}
}
