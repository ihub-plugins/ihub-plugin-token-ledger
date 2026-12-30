package main

import (
	"sort"
	"strings"
	"time"
)

type dayBucket struct {
	date     string
	usd, sav float64
	tokens   int64
	sessions map[string]bool
	models   map[string]float64
	modelOrd []string
}

type groupEnt struct {
	id, name        string
	usd, sav        float64
	in, out, cr, cw int64
	tokens          int64
	sessions        map[string]bool
}

func (g *groupEnt) add(r usageRecord) {
	g.usd += r.USD
	g.sav += r.Saved
	g.in += r.In
	g.out += r.Out
	g.cr += r.CR
	g.cw += r.CW
	g.tokens += r.Total
	g.sessions[r.Session] = true
}

func finalizeGroups(store map[string]*groupEnt, order []string) []map[string]any {
	out := []map[string]any{}
	for _, k := range order {
		v := store[k]
		denom := v.in + v.cr + v.cw
		hit := 0.0
		if denom > 0 {
			hit = roundDigitsTL(float64(v.cr)/float64(denom)*100.0, 1)
		}
		out = append(out, map[string]any{
			"id": v.id, "name": v.name, "usd": roundDigitsTL(v.usd, 4), "saved_usd": roundDigitsTL(v.sav, 4),
			"tokens": v.tokens, "in": v.in, "out": v.out, "cr": v.cr, "cw": v.cw,
			"cache_hit_pct": hit, "sessions": len(v.sessions),
		})
	}
	sort.SliceStable(out, func(i, j int) bool {
		ui, uj := out[i]["usd"].(float64), out[j]["usd"].(float64)
		if ui != uj {
			return ui > uj
		}
		return out[i]["tokens"].(int64) > out[j]["tokens"].(int64)
	})
	return out
}

type flowItem struct {
	key string
	val float64
}

func topFlows(m map[string]float64, ord []string, n int) []flowItem {
	items := make([]flowItem, 0, len(m))
	for _, k := range ord {
		items = append(items, flowItem{key: k, val: m[k]})
	}
	sort.SliceStable(items, func(i, j int) bool { return items[i].val > items[j].val })
	if len(items) > n {
		items = items[:n]
	}
	return items
}

func (s *tlScanner) Snapshot(days int, agentFilter, projectFilter string) map[string]any {
	opts := loadOptions()
	if days < 1 {
		days = 1
	}
	if days > 365 {
		days = 365
	}
	now := time.Now().In(time.Local)
	todayStr := now.Format("2006-01-02")
	todayStartMS := time.Date(now.Year(), now.Month(), now.Day(), 0, 0, 0, 0, time.Local).UnixMilli()
	periodStartMS := now.AddDate(0, 0, -days).UnixMilli()
	heatmapDays := days
	if heatmapDays < 90 {
		heatmapDays = 90
	}
	af, pf := strings.ToLower(strings.TrimSpace(agentFilter)), strings.ToLower(strings.TrimSpace(projectFilter))
	raw := s.loadRecords(heatmapDays)

	dailyMap := map[string]*dayBucket{}
	dailyOrder := []string{}
	for i := heatmapDays - 1; i >= 0; i-- {
		d := now.AddDate(0, 0, -i).Format("2006-01-02")
		dailyMap[d] = &dayBucket{date: d, sessions: map[string]bool{}, models: map[string]float64{}}
		dailyOrder = append(dailyOrder, d)
	}
	hourly := make([]map[string]any, 24)
	for h := 0; h < 24; h++ {
		hourly[h] = map[string]any{"hour": h, "usd": 0.0, "tokens": int64(0)}
	}

	var todayUSD, todaySaved, periodUSD, periodSaved float64
	var todayTokens, totIn, totOut, totCR, totCW int64
	periodSessions := map[string]bool{}
	byAgent, byModel, byProject := map[string]*groupEnt{}, map[string]*groupEnt{}, map[string]*groupEnt{}
	ordA, ordM, ordP := []string{}, []string{}, []string{}
	type sessEnt struct {
		data            map[string]any
		lastTS          int64
		in, out, cr, cw int64
		tokens          int64
		usd, sav        float64
	}
	bySess := map[string]*sessEnt{}
	ordSess := []string{}

	flowAM, flowMP := map[string]float64{}, map[string]float64{}
	ordAM, ordMP := []string{}, []string{}

	for _, r := range raw {
		if af != "" && strings.ToLower(r.Agent) != af {
			continue
		}
		if pf != "" && !strings.Contains(strings.ToLower(r.Project), pf) {
			continue
		}
		if db := dailyMap[r.Day]; db != nil {
			db.usd += r.USD
			db.sav += r.Saved
			db.tokens += r.Total
			db.sessions[r.Session] = true
			if _, exists := db.models[r.Model]; !exists {
				db.modelOrd = append(db.modelOrd, r.Model)
			}
			db.models[r.Model] += r.USD
		}
		if r.TS >= todayStartMS {
			todayUSD += r.USD
			todaySaved += r.Saved
			todayTokens += r.Total
			hr := time.UnixMilli(r.TS).In(time.Local).Hour()
			hourly[hr]["usd"] = numFVal(hourly[hr]["usd"]) + r.USD
			hourly[hr]["tokens"] = hourly[hr]["tokens"].(int64) + r.Total
		}
		if r.TS < periodStartMS {
			continue
		}
		periodUSD += r.USD
		periodSaved += r.Saved
		totIn += r.In
		totOut += r.Out
		totCR += r.CR
		totCW += r.CW
		skey := r.Agent + ":" + r.Session
		periodSessions[skey] = true

		for _, spec := range []struct {
			store map[string]*groupEnt
			ord   *[]string
			key   string
			name  string
		}{
			{byAgent, &ordA, r.Agent, agentLabel(r.Agent)},
			{byModel, &ordM, r.Model, r.Model},
			{byProject, &ordP, r.Project, r.Project},
		} {
			ent := spec.store[spec.key]
			if ent == nil {
				ent = &groupEnt{id: spec.key, name: spec.name, sessions: map[string]bool{}}
				spec.store[spec.key] = ent
				*spec.ord = append(*spec.ord, spec.key)
			}
			ent.add(r)
		}
		se := bySess[skey]
		if se == nil {
			se = &sessEnt{data: map[string]any{
				"id": r.Session, "agent": r.Agent, "agent_name": agentLabel(r.Agent), "model": r.Model, "project": r.Project,
			}}
			bySess[skey] = se
			ordSess = append(ordSess, skey)
		}
		if r.TS > se.lastTS {
			se.lastTS = r.TS
		}
		se.data["last_ts"] = se.lastTS
		se.data["model"] = r.Model
		se.usd += r.USD
		se.sav += r.Saved
		se.in += r.In
		se.out += r.Out
		se.cr += r.CR
		se.cw += r.CW
		se.tokens += r.Total

		kAM := agentLabel(r.Agent) + "\x00" + r.Model
		if _, exists := flowAM[kAM]; !exists {
			ordAM = append(ordAM, kAM)
		}
		flowAM[kAM] += r.USD
		kMP := r.Model + "\x00" + r.Project
		if _, exists := flowMP[kMP]; !exists {
			ordMP = append(ordMP, kMP)
		}
		flowMP[kMP] += r.USD
	}

	agentsList := finalizeGroups(byAgent, ordA)
	modelsList := finalizeGroups(byModel, ordM)
	projectsList := finalizeGroups(byProject, ordP)

	sessionsList := []map[string]any{}
	for _, k := range ordSess {
		se := bySess[k]
		denom := se.in + se.cr + se.cw
		hit := 0.0
		if denom > 0 {
			hit = roundDigitsTL(float64(se.cr)/float64(denom)*100.0, 1)
		}
		se.data["cache_hit_pct"] = hit
		se.data["usd"] = roundDigitsTL(se.usd, 4)
		se.data["saved_usd"] = roundDigitsTL(se.sav, 4)
		se.data["in"] = se.in
		se.data["out"] = se.out
		se.data["cr"] = se.cr
		se.data["cw"] = se.cw
		se.data["tokens"] = se.tokens
		sessionsList = append(sessionsList, se.data)
	}

	sort.SliceStable(sessionsList, func(i, j int) bool {
		ui := numFVal(sessionsList[i]["usd"])
		uj := numFVal(sessionsList[j]["usd"])
		if ui != uj {
			return ui > uj
		}
		return numFInt64(sessionsList[i]["last_ts"]) > numFInt64(sessionsList[j]["last_ts"])
	})

	topAgents, topModels, topProjects := map[string]bool{}, map[string]bool{}, map[string]bool{}
	sanAgents, sanModels, sanProjects := []string{}, []string{}, []string{}
	for i, a := range agentsList {
		if i < 8 {
			n := strVal(a["name"])
			topAgents[n] = true
			sanAgents = append(sanAgents, n)
		}
	}
	for i, m := range modelsList {
		if i < 7 {
			n := strVal(m["name"])
			topModels[n] = true
			sanModels = append(sanModels, n)
		}
	}
	for i, p := range projectsList {
		if i < 7 {
			n := strVal(p["name"])
			topProjects[n] = true
			sanProjects = append(sanProjects, n)
		}
	}
	sankeyLinks := []map[string]any{}
	for _, f := range topFlows(flowAM, ordAM, 24) {
		parts := strings.SplitN(f.key, "\x00", 2)
		if len(parts) != 2 || f.val <= 0.0001 {
			continue
		}
		if topAgents[parts[0]] && topModels[parts[1]] {
			sankeyLinks = append(sankeyLinks, map[string]any{"source": "a:" + parts[0], "target": "m:" + parts[1], "value": roundDigitsTL(f.val, 4)})
		}
	}
	for _, f := range topFlows(flowMP, ordMP, 24) {
		parts := strings.SplitN(f.key, "\x00", 2)
		if len(parts) != 2 || f.val <= 0.0001 {
			continue
		}
		if topModels[parts[0]] && topProjects[parts[1]] {
			sankeyLinks = append(sankeyLinks, map[string]any{"source": "m:" + parts[0], "target": "p:" + parts[1], "value": roundDigitsTL(f.val, 4)})
		}
	}

	dailyList := []map[string]any{}
	for _, d := range dailyOrder {
		v := dailyMap[d]
		topModel := ""
		best := -1.0
		for _, mk := range v.modelOrd {
			if val := v.models[mk]; val > best {
				best = val
				topModel = mk
			}
		}
		dailyList = append(dailyList, map[string]any{
			"date": v.date, "usd": roundDigitsTL(v.usd, 4), "saved_usd": roundDigitsTL(v.sav, 4),
			"tokens": v.tokens, "sessions": len(v.sessions), "top_model": topModel,
		})
	}

	totalInputSide := totIn + totCR + totCW
	cacheHitPct := 0.0
	if totalInputSide > 0 {
		cacheHitPct = roundDigitsTL(float64(totCR)/float64(totalInputSide)*100.0, 1)
	}
	hoursElapsed := mathMaxFloat(0.5, float64(now.Hour())+float64(now.Minute())/60.0)
	burnRate := roundDigitsTL(todayUSD/hoursElapsed, 4)
	cur := opts.Currency
	rate := opts.USDCNY
	if rate <= 0 {
		rate = 7.25
	}
	budgetDenom := mathMaxFloat(0.01, opts.DailyBudgetUSD)
	if budgetDenom <= 0 {
		budgetDenom = 20.0
	}
	sessions30 := sessionsList
	if len(sessions30) > 30 {
		sessions30 = sessions30[:30]
	}

	return map[string]any{
		"ok": true, "ts": time.Now().UnixMilli(), "days": days, "today_date": todayStr, "theme": hostThemeTL(), "options": opts,
		"summary": map[string]any{
			"today_usd": roundDigitsTL(todayUSD, 4), "today_human": formatUSD(todayUSD, cur, rate),
			"today_tokens": todayTokens, "today_tokens_human": formatTokens(todayTokens),
			"period_usd": roundDigitsTL(periodUSD, 4), "period_human": formatUSD(periodUSD, cur, rate),
			"period_tokens": totIn + totOut + totCR + totCW, "period_tokens_human": formatTokens(totIn + totOut + totCR + totCW),
			"cache_hit_pct": cacheHitPct, "cache_saved_usd": roundDigitsTL(periodSaved, 4), "cache_saved_human": formatUSD(periodSaved, cur, rate),
			"today_saved_usd": roundDigitsTL(todaySaved, 4), "sessions": len(periodSessions), "burn_rate_hr": burnRate,
			"daily_budget_pct": roundDigitsTL(mathMinFloat(999.0, todayUSD/mathMaxFloat(0.01, opts.DailyBudgetUSD)*100.0), 1),
			"in_tokens":        totIn, "out_tokens": totOut, "cache_read_tokens": totCR, "cache_write_tokens": totCW,
		},
		"daily": dailyList,
		"hourly_today": func() []map[string]any {
			for i := range hourly {
				hourly[i]["usd"] = roundDigitsTL(numFVal(hourly[i]["usd"]), 4)
			}
			return hourly
		}(),
		"agents": agentsList, "models": modelsList, "projects": projectsList,
		"sankey":   map[string]any{"agents": sanAgents, "models": sanModels, "projects": sanProjects, "links": sankeyLinks},
		"sessions": sessions30,
	}
}

func agentLabel(id string) string {
	if v, ok := agentLabels[id]; ok {
		return v
	}
	return id
}

func numFVal(v any) float64 {
	f, _ := numF(v)
	return f
}

func numFInt64(v any) int64 { return int64(numFVal(v)) }
func mathMaxFloat(a, b float64) float64 {
	if a > b {
		return a
	}
	return b
}
func mathMinFloat(a, b float64) float64 {
	if a < b {
		return a
	}
	return b
}
