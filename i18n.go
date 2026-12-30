package main

import (
	_ "embed"
	"encoding/json"
	"math"
	"strconv"
	"strings"

	kit "ihub-plugin-token-ledger/kit"
)

//go:embed locales/zh-CN.json
var zhRaw []byte

//go:embed locales/en.json
var enRaw []byte

//go:embed hero.html
var heroHTML string

var catZH, catEN map[string]string

func init() {
	_ = json.Unmarshal(zhRaw, &catZH)
	_ = json.Unmarshal(enRaw, &catEN)
}

func pyVarStr(v any) string {
	switch x := v.(type) {
	case string:
		return x
	case float64:
		if math.Abs(x-math.Trunc(x)) < 1e-9 {
			return strconv.FormatFloat(x, 'f', 1, 64)
		}
		return strconv.FormatFloat(x, 'f', -1, 64)
	case int:
		return strconv.Itoa(x)
	case int64:
		return strconv.FormatInt(x, 10)
	default:
		return ""
	}
}

func tr(locale, key string, vars map[string]any) string {
	s := ""
	if kit.IsZh(locale) {
		s = catZH[key]
	}
	if s == "" {
		s = catEN[key]
	}
	if s == "" {
		s = key
	}
	for k, v := range vars {
		s = strings.ReplaceAll(s, "{"+k+"}", pyVarStr(v))
	}
	return s
}
