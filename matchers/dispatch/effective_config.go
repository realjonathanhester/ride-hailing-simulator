package dispatch

import (
	"bytes"
	"encoding/json"
	"math"
	"reflect"
	"strings"
)

// EffectiveConfig returns every dispatch setting of a run at full default
// resolution: DefaultConfig overlaid with the keys written to the run's
// dispatch_config.json. Keys that file leaves out while their feature is off
// (the reposition settings and batch_assignment_enabled) come back at their
// defaults, so a viewer can show reposition_enabled false against true. Keys
// in written that are not dispatch settings are kept as written. Empty input
// means the defaults. It only reads; it never changes written output.
func EffectiveConfig(written []byte) (map[string]any, error) {
	out := map[string]any{}
	value := reflect.ValueOf(DefaultConfig())
	structType := value.Type()
	for i := 0; i < structType.NumField(); i++ {
		name := strings.Split(structType.Field(i).Tag.Get("toml"), ",")[0]
		if name == "" || name == "-" {
			continue
		}
		field := value.Field(i).Interface()
		if dollars, ok := field.(Dollars); ok {
			if math.IsInf(float64(dollars), 1) {
				out[name] = "+Inf"
			} else {
				out[name] = float64(dollars)
			}
			continue
		}
		out[name] = field
	}
	if len(bytes.TrimSpace(written)) == 0 {
		return out, nil
	}
	var recorded map[string]any
	decoder := json.NewDecoder(bytes.NewReader(written))
	decoder.UseNumber()
	if err := decoder.Decode(&recorded); err != nil {
		return nil, err
	}
	for key, v := range recorded {
		out[key] = v
	}
	return out, nil
}
