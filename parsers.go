package main

import (
	"bufio"
	"encoding/json"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

func readLines(path string, maxLineBytes int) []string {
	f, err := os.Open(path)
	if err != nil {
		return nil
	}
	defer func() { _ = f.Close() }()
	sc := bufio.NewScanner(f)
	bufSize := 4 * 1024 * 1024
	if maxLineBytes > bufSize {
		bufSize = maxLineBytes
	}
	sc.Buffer(make([]byte, 64*1024), bufSize)
	lines := []string{}
	for sc.Scan() {
		lines = append(lines, sc.Text())
	}
	return lines
}

func parseMapJSON(s string) map[string]any {
	var m map[string]any
	if json.Unmarshal([]byte(s), &m) != nil {
		return nil
	}
	return m
}

func parseClaudeJSONL(path, projectFallback string) []usageRecord {
	byMsg := map[string]usageRecord{}
	order := []string{}
	cwdSeen := ""
	fbIdx := 0
	defaultTS := fileMtimeMS(path)
	for _, line := range readLines(path, 8*1024*1024) {
		line = strings.TrimSpace(line)
		if line == "" || !strings.Contains(line, `"usage"`) {
			continue
		}
		ev := parseMapJSON(line)
		if ev == nil {
			continue
		}
		if c, ok := ev["cwd"].(string); ok && c != "" {
			cwdSeen = c
		}
		msg, _ := ev["message"].(map[string]any)
		if msg == nil {
			continue
		}
		u, _ := msg["usage"].(map[string]any)
		if u == nil {
			continue
		}
		inT, outT := intOfMap(u, "input_tokens"), intOfMap(u, "output_tokens")
		crT, cwT := intOfMap(u, "cache_read_input_tokens"), intOfMap(u, "cache_creation_input_tokens")
		if inT+outT+crT+cwT <= 0 {
			continue
		}
		ts := parseISOMS(ev["timestamp"])
		if ts == 0 {
			ts = defaultTS
		}
		model := prettyModel(strVal(msg["model"]))
		if strVal(msg["model"]) == "" {
			model = "claude-sonnet-4"
		}
		mid := strVal(msg["id"])
		if mid == "" {
			mid = "row-" + itoa(fbIdx)
		}
		fbIdx++
		if _, exists := byMsg[mid]; !exists {
			order = append(order, mid)
		}
		byMsg[mid] = makeRec(ts, "claude", model, projectFromCWD(cwdSeen, projectFallback), stemName(path), inT, outT, crT, cwT)
	}
	out := make([]usageRecord, 0, len(order))
	for _, k := range order {
		out = append(out, byMsg[k])
	}
	return out
}

func parseCodexJSONL(path string) []usageRecord {
	records := []usageRecord{}
	cwdSeen, modelSeen := "", "gpt-5-codex"
	var prevIn, prevCR, prevOut int64
	defaultTS := fileMtimeMS(path)
	for _, line := range readLines(path, 8*1024*1024) {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		ev := parseMapJSON(line)
		if ev == nil {
			continue
		}
		payload := ev
		if p, ok := ev["payload"].(map[string]any); ok && p != nil {
			payload = p
		}
		if c, ok := payload["cwd"].(string); ok && c != "" {
			cwdSeen = c
		}
		if m, ok := payload["model"].(string); ok && m != "" {
			modelSeen = prettyModel(m)
		}
		info, _ := payload["info"].(map[string]any)
		if info == nil {
			continue
		}
		last, _ := info["last_token_usage"].(map[string]any)
		total, _ := info["total_token_usage"].(map[string]any)
		var inT, outT, crT int64
		if last != nil {
			inT = intOfMap(last, "input_tokens")
			crT = intOfMap(last, "cached_input_tokens")
			outT = intOfMap(last, "output_tokens") + intOfMap(last, "reasoning_output_tokens")
			inT = maxI64s(0, inT-crT)
		} else if total != nil {
			ti, tcr, to := intOfMap(total, "input_tokens"), intOfMap(total, "cached_input_tokens"), intOfMap(total, "output_tokens")
			di, dcr, do := maxI64s(0, ti-prevIn), maxI64s(0, tcr-prevCR), maxI64s(0, to-prevOut)
			prevIn, prevCR, prevOut = ti, tcr, to
			inT, crT, outT = maxI64s(0, di-dcr), dcr, do
		}
		if inT+outT+crT <= 0 {
			continue
		}
		ts := parseISOMS(ev["timestamp"])
		if ts == 0 {
			ts = defaultTS
		}
		records = append(records, makeRec(ts, "codex", modelSeen, projectFromCWD(cwdSeen, "codex"), stemName(path), inT, outT, crT, 0))
	}
	return records
}

func parseGeminiJSON(path, agent string) []usageRecord {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	var data map[string]any
	if json.Unmarshal(raw, &data) != nil || data == nil {
		return nil
	}
	msgs, _ := data["messages"].([]any)
	if msgs == nil {
		return nil
	}
	grandDir := filepath.Dir(filepath.Dir(path))
	proj := clipRunesTL(filepath.Base(grandDir), 16)
	defaultTS := fileMtimeMS(path)
	out := []usageRecord{}
	for _, item := range msgs {
		m, ok := item.(map[string]any)
		if !ok {
			continue
		}
		tok, ok := m["tokens"].(map[string]any)
		if !ok || tok == nil {
			continue
		}
		inT, crT := intOfMap(tok, "input"), intOfMap(tok, "cached")
		outT := intOfMap(tok, "output") + intOfMap(tok, "thoughts")
		inT = maxI64s(0, inT-crT)
		if inT+outT+crT <= 0 {
			continue
		}
		ts := parseISOMS(m["timestamp"])
		if ts == 0 {
			ts = defaultTS
		}
		defModel := "qwen"
		if agent == "gemini" {
			defModel = "gemini-2.5-pro"
		}
		model := strVal(m["model"])
		if model == "" {
			model = defModel
		}
		out = append(out, makeRec(ts, agent, prettyModel(model), proj, stemName(path), inT, outT, crT, 0))
	}
	return out
}

func clipRunesTL(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}

func itoa(i int) string {
	return strconv.Itoa(i)
}

func parseGenericJSONL(path, agent string) []usageRecord {
	out := []usageRecord{}
	defaultTS := fileMtimeMS(path)
	proj := filepath.Base(filepath.Dir(path))
	if proj == "" {
		proj = agent
	}
	for _, line := range readLines(path, 8*1024*1024) {
		if !strings.Contains(line, `"usage"`) {
			continue
		}
		ev := parseMapJSON(line)
		if ev == nil {
			continue
		}
		u, ok := ev["usage"].(map[string]any)
		if !ok || u == nil {
			if m, ok := ev["message"].(map[string]any); ok {
				u, _ = m["usage"].(map[string]any)
			}
		}
		if u == nil {
			continue
		}
		inT := firstInt64(u, "input_tokens", "prompt_tokens")
		outT := firstInt64(u, "output_tokens", "completion_tokens")
		crT := firstInt64(u, "cache_read_input_tokens", "cached_tokens")
		cwT := intOfMap(u, "cache_creation_input_tokens")
		if inT+outT+crT+cwT <= 0 {
			continue
		}
		ts := parseISOMS(ev["timestamp"])
		if ts == 0 {
			ts = parseISOMS(ev["ts"])
		}
		if ts == 0 {
			ts = defaultTS
		}
		model := strVal(ev["model"])
		if model == "" {
			model = agent
		}
		out = append(out, makeRec(ts, agent, prettyModel(model), proj, stemName(path), inT, outT, crT, cwT))
	}
	return out
}

func firstInt64(m map[string]any, keys ...string) int64 {
	for _, k := range keys {
		if v, ok := numF(m[k]); ok {
			return int64(v)
		}
	}
	return 0
}
