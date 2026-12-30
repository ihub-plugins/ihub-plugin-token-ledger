package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"strings"

	"github.com/klauspost/compress/zstd"
)

func cleanAgyArg(v any) string {
	s := strings.TrimSpace(strVal(v))
	if len(s) >= 2 && s[0] == '"' && s[len(s)-1] == '"' {
		var parsed string
		if json.Unmarshal([]byte(s), &parsed) == nil {
			return parsed
		}
		return s[1 : len(s)-1]
	}
	return s
}

func parseAntigravityJSONL(path string) []usageRecord {
	sessionID := filepath.Base(dir2Parent(path))
	projectSeen := ""
	defaultTS := fileMtimeMS(path)
	out := []usageRecord{}
	for _, line := range readLines(path, 16*1024*1024) {
		line = strings.TrimSpace(line)
		if line == "" || !strings.Contains(line, `"PLANNER_RESPONSE"`) {
			continue
		}
		ev := parseMapJSON(line)
		if ev == nil || strVal(ev["type"]) != "PLANNER_RESPONSE" {
			continue
		}
		if projectSeen == "" {
			if tcalls, ok := ev["tool_calls"].([]any); ok {
				done := false
				for _, tcRaw := range tcalls {
					tc, ok := tcRaw.(map[string]any)
					if !ok {
						continue
					}
					args, ok := tc["args"].(map[string]any)
					if !ok || args == nil {
						continue
					}
					for _, k := range []string{"Path", "Cwd", "path", "cwd"} {
						cand := cleanAgyArg(args[k])
						if strings.HasPrefix(cand, "/") && !strings.Contains(cand, "/.gemini/antigravity/") {
							parts := []string{}
							for _, p := range strings.Split(cand, "/") {
								if p != "" {
									parts = append(parts, p)
								}
							}
							if len(parts) >= 3 {
								parent := cand
								if strings.Contains(parts[len(parts)-1], ".") {
									idx := strings.LastIndexByte(cand, '/')
									if idx > 0 {
										parent = cand[:idx]
									}
								}
								projectSeen = projectFromCWD(parent, "antigravity")
								done = true
								break
							}
						}
					}
					if done {
						break
					}
				}
			}
		}
		inT, outT := intOfMap(ev, "input_tokens"), intOfMap(ev, "output_tokens")
		crT := intOfMap(ev, "cache_read_tokens")
		cwT := intOfMap(ev, "cache_creation_tokens")
		if cwT == 0 {
			cwT = intOfMap(ev, "cache_write_tokens")
		}
		if inT+outT+crT+cwT <= 0 {
			continue
		}
		ts := parseISOMS(ev["created_at"])
		if ts == 0 {
			ts = defaultTS
		}
		model := strVal(ev["model"])
		if model == "" {
			model = "gemini-2.5-pro"
		}
		out = append(out, makeRec(ts, "antigravity", prettyModel(model), "antigravity", sessionID, inT, outT, crT, cwT))
	}
	if projectSeen != "" {
		for i := range out {
			if out[i].Project == "antigravity" {
				out[i].Project = projectSeen
			}
		}
	}
	return out
}

func dir2Parent(path string) string {
	// <conv>/.system_generated/logs/file -> 3 Dir calls lands at <conv>
	d1 := filepath.Dir(path)
	d2 := filepath.Dir(d1)
	d3 := filepath.Dir(d2)
	return d3
}

func extractDSHUsage(ev map[string]any) map[string]any {
	data, _ := ev["data"].(map[string]any)
	var msg map[string]any
	if data != nil {
		msg, _ = data["message"].(map[string]any)
	}
	var cands []any
	if data != nil {
		cands = append(cands, data["usage"], data["tokenUsage"])
	}
	if msg != nil {
		cands = append(cands, msg["usage"])
	}
	cands = append(cands, ev["usage"])
	for _, c := range cands {
		if m, ok := c.(map[string]any); ok && m != nil {
			return m
		}
	}
	return nil
}

func decompressZstdFile(path string) string {
	raw, err := os.ReadFile(path)
	if err != nil || len(raw) > 16*1024*1024 {
		return ""
	}
	r, err := zstd.NewReader(nil)
	if err != nil {
		return ""
	}
	defer r.Close()
	out, err := r.DecodeAll(raw, nil)
	if err != nil {
		return ""
	}
	return string(out)
}

func parseDSHJSONL(path string) []usageRecord {
	defaultTS := fileMtimeMS(path)
	sessionID := filepath.Base(filepath.Dir(path))
	if sessionID == "" {
		sessionID = stemName(path)
	}
	cwdSeen, modelSeen := "", "deepseek-chat"
	var lines []string
	if strings.HasSuffix(filepath.Base(path), ".zstd") {
		text := decompressZstdFile(path)
		if text == "" {
			return nil
		}
		lines = strings.Split(text, "\n")
	} else {
		lines = readLines(path, 16*1024*1024)
	}
	out := []usageRecord{}
	for _, line := range lines {
		line = strings.TrimSpace(line)
		if line == "" || line[0] != '{' {
			continue
		}
		ev := parseMapJSON(line)
		if ev == nil {
			continue
		}
		dtype := strVal(ev["type"])
		data, _ := ev["data"].(map[string]any)
		if dtype == "session" {
			if id, ok := ev["id"].(string); ok && id != "" {
				sessionID = id
			}
			if c, ok := ev["cwd"].(string); ok && c != "" {
				cwdSeen = c
			}
		} else if dtype == "working-directory/change" && data != nil {
			cwd := strVal(data["cwd"])
			if cwd == "" {
				cwd = strVal(data["to"])
			}
			if cwd != "" {
				cwdSeen = cwd
			}
		} else if dtype == "model/selection" && data != nil {
			if m := strVal(data["model"]); m != "" {
				modelSeen = prettyModel(m)
			}
		}
		if data != nil && data["model"] != nil && dtype != "model/selection" {
			if m := strVal(data["model"]); m != "" {
				modelSeen = prettyModel(m)
			}
		}
		u := extractDSHUsage(ev)
		if u == nil {
			continue
		}
		ptd, _ := u["prompt_tokens_details"].(map[string]any)
		ctd, _ := u["completion_tokens_details"].(map[string]any)
		crT := firstInt64(u, "prompt_cache_hit_tokens", "cache_read_input_tokens", "cached_tokens", "cacheReadTokens")
		if crT == 0 {
			crT = intOfMap(ptd, "cached_tokens")
		}
		cwT := intOfMap(u, "cache_creation_input_tokens")
		if cwT == 0 {
			cwT = intOfMap(u, "cacheWriteTokens")
		}
		var inT int64
		if u["prompt_cache_miss_tokens"] != nil {
			inT = intOfMap(u, "prompt_cache_miss_tokens")
		} else {
			rawIn := firstInt64(u, "input_tokens", "prompt_tokens", "inputTokens")
			if _, hasP := u["prompt_tokens"]; hasP || ptd["cached_tokens"] != nil {
				inT = maxI64s(0, rawIn-crT)
			} else {
				inT = rawIn
			}
		}
		outT := firstInt64(u, "output_tokens", "completion_tokens", "outputTokens")
		if u["reasoning_tokens"] != nil && outT == 0 {
			outT += intOfMap(u, "reasoning_tokens")
		} else if ctd != nil && ctd["reasoning_tokens"] != nil && outT == 0 {
			outT += intOfMap(ctd, "reasoning_tokens")
		}
		if inT+outT+crT+cwT <= 0 {
			continue
		}
		ts := parseISOMS(ev["time"])
		if ts == 0 {
			ts = parseISOMS(ev["timestamp"])
		}
		if ts == 0 {
			ts = parseISOMS(ev["createdAt"])
		}
		if ts == 0 {
			ts = defaultTS
		}
		out = append(out, makeRec(ts, "dsh", modelSeen, projectFromCWD(cwdSeen, "dsh"), sessionID, inT, outT, crT, cwT))
	}
	return out
}
