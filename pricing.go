package main

import (
	_ "embed"
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	kit "ihub-plugin-token-ledger/kit"
)

//go:embed pricing_rules.json
var pricingRulesJSON []byte

type priceRate struct {
	Needle          string
	In, Out, CR, CW float64
}

var pricingRules []priceRate

func init() {
	var raw [][2]json.RawMessage
	if json.Unmarshal(pricingRulesJSON, &raw) == nil {
		for _, r := range raw {
			if len(r) != 2 {
				continue
			}
			var needle string
			var rates [4]float64
			if json.Unmarshal(r[0], &needle) == nil && json.Unmarshal(r[1], &rates) == nil {
				pricingRules = append(pricingRules, priceRate{Needle: needle, In: rates[0], Out: rates[1], CR: rates[2], CW: rates[3]})
			}
		}
	}
}

func pricingForModel(model string) (float64, float64, float64, float64) {
	low := strings.ToLower(strings.TrimSpace(model))
	if low != "" {
		for _, p := range pricingRules {
			if strings.Contains(low, p.Needle) {
				return p.In, p.Out, p.CR, p.CW
			}
		}
	}
	return 2.0, 8.0, 0.25, 2.5
}

func computeCost(model string, in, out, cr, cw int64) (float64, float64) {
	ri, ro, rcr, rcw := pricingForModel(model)
	inT, outT, crT, cwT := max64(0, in), max64(0, out), max64(0, cr), max64(0, cw)
	actual := (float64(inT)*ri + float64(outT)*ro + float64(crT)*rcr + float64(cwT)*rcw) / 1000000.0
	saved := math.Max(0.0, (ri-rcr)*float64(crT)/1000000.0)
	return actual, saved
}

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func prettyModel(m string) string {
	m = strings.TrimSpace(m)
	if m == "" {
		return "unknown"
	}
	parts := strings.Split(m, "-")
	if len(parts) > 2 && len(parts[len(parts)-1]) == 8 && isDigitsTL(parts[len(parts)-1]) {
		return strings.Join(parts[:len(parts)-1], "-")
	}
	return m
}

func isDigitsTL(s string) bool {
	if s == "" {
		return false
	}
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return false
		}
	}
	return true
}

func formatTokens(n int64) string {
	v := n
	if v < 0 {
		v = 0
	}
	switch {
	case v >= 1000000000:
		return strconv.FormatFloat(float64(v)/1e9, 'f', 2, 64) + "B"
	case v >= 1000000:
		return strconv.FormatFloat(float64(v)/1e6, 'f', 2, 64) + "M"
	case v >= 1000:
		return strconv.FormatFloat(float64(v)/1e3, 'f', 1, 64) + "K"
	default:
		return strconv.FormatInt(v, 10)
	}
}

func commaFixed(v float64) string {
	s := strconv.FormatFloat(v, 'f', 2, 64)
	parts := strings.SplitN(s, ".", 2)
	w := parts[0]
	var b strings.Builder
	n := len(w)
	rem := n % 3
	if rem == 0 {
		rem = 3
	}
	b.WriteString(w[:rem])
	for i := rem; i < n; i += 3 {
		b.WriteByte(',')
		b.WriteString(w[i : i+3])
	}
	if len(parts) == 2 {
		return b.String() + "." + parts[1]
	}
	return b.String()
}

func formatUSD(amount float64, currency string, rate float64) string {
	val := amount
	if val < 0 {
		val = 0
	}
	if strings.ToUpper(currency) == "CNY" {
		cny := val * rate
		if cny < 0.01 && cny > 0 {
			return "¥<0.01"
		}
		return "¥" + commaFixed(cny)
	}
	if val < 0.01 && val > 0 {
		return "$<0.01"
	}
	return "$" + commaFixed(val)
}

type ledgerOptions struct {
	Currency         string  `json:"currency"`
	USDCNY           float64 `json:"usd_cny"`
	DailyBudgetUSD   float64 `json:"daily_budget_usd"`
	MonthlyBudgetUSD float64 `json:"monthly_budget_usd"`
}

func optionsPath() string {
	return pluginDataPath("token-ledger.json")
}

func defaultOptions() ledgerOptions {
	return ledgerOptions{Currency: "USD", USDCNY: 7.25, DailyBudgetUSD: 20.0, MonthlyBudgetUSD: 300.0}
}

func loadOptions() ledgerOptions {
	opts := defaultOptions()
	raw, err := os.ReadFile(optionsPath())
	if err != nil {
		return opts
	}
	var m map[string]any
	if json.Unmarshal(raw, &m) != nil {
		return opts
	}
	if c, ok := m["currency"].(string); ok && c != "" {
		opts.Currency = c
	}
	if v, ok := numF(m["usd_cny"]); ok && v > 0 {
		opts.USDCNY = v
	}
	if v, ok := numF(m["daily_budget_usd"]); ok && v > 0 {
		opts.DailyBudgetUSD = v
	}
	if v, ok := numF(m["monthly_budget_usd"]); ok && v > 0 {
		opts.MonthlyBudgetUSD = v
	}
	return opts
}

func saveOptions(body map[string]any) ledgerOptions {
	opts := loadOptions()
	if v, ok := body["currency"]; ok {
		c := strings.ToUpper(strings.TrimSpace(strVal(v)))
		if c == "USD" || c == "CNY" {
			opts.Currency = c
		}
	}
	if v, ok := numF(body["usd_cny"]); ok {
		opts.USDCNY = math.Max(1.0, math.Min(20.0, v))
	}
	if v, ok := numF(body["daily_budget_usd"]); ok {
		opts.DailyBudgetUSD = math.Max(1.0, math.Min(10000.0, v))
	}
	if v, ok := numF(body["monthly_budget_usd"]); ok {
		opts.MonthlyBudgetUSD = math.Max(1.0, math.Min(100000.0, v))
	}
	raw, _ := json.MarshalIndent(opts, "", "  ")
	_ = kit.WriteFileAtomic(optionsPath(), raw, 0o644)
	return opts
}

func hostThemeTL() string {
	dir := kit.ConfigRoot()
	for _, name := range []string{"ihub.yaml"} {
		if b, err := os.ReadFile(filepath.Join(dir, name)); err == nil {
			for _, ln := range strings.Split(string(b), "\n") {
				t := strings.TrimSpace(strings.SplitN(ln, "#", 2)[0])
				if strings.HasPrefix(t, "theme:") {
					v := strings.ToLower(strings.Trim(strings.TrimSpace(t[6:]), "'\""))
					if v == "light" || v == "dark" {
						return v
					}
				}
			}
		}
	}
	return "dark"
}

func roundDigitsTL(v float64, n int) float64 {
	p := math.Pow10(n)
	return math.RoundToEven(v*p) / p
}

func numF(v any) (float64, bool) {
	switch x := v.(type) {
	case float64:
		return x, true
	case int:
		return float64(x), true
	case int64:
		return float64(x), true
	case string:
		f, err := strconv.ParseFloat(strings.TrimSpace(x), 64)
		return f, err == nil
	default:
		return 0, false
	}
}

func strVal(v any) string {
	s, _ := v.(string)
	return s
}

func intOfMap(m map[string]any, k string) int64 {
	if m == nil {
		return 0
	}
	if f, ok := numF(m[k]); ok {
		return int64(f)
	}
	return 0
}

func maxI64s(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func pluginDataPath(fileName string) string {
	dir := strings.TrimSpace(os.Getenv("IHUB_DATA_DIR"))
	if dir == "" {
		dir = filepath.Join(kit.ConfigRoot(), "data", "token-ledger")
	}
	target := filepath.Join(dir, fileName)
	if _, err := os.Stat(target); os.IsNotExist(err) {
		legacy := filepath.Join(kit.ConfigRoot(), fileName)
		if fi, lerr := os.Stat(legacy); lerr == nil && !fi.IsDir() {
			if os.MkdirAll(filepath.Dir(target), 0o755) == nil {
				_ = os.Rename(legacy, target)
			}
		}
	}
	return target
}
