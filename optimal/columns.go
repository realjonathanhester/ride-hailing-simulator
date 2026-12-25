package optimal

import (
	"encoding/json"
	"fmt"
	"os"
)

// Column is one chain offered to the master problem.
type Column struct {
	Shift int    `json:"shift"`
	Trips []int  `json:"trips"`
	Long  []bool `json:"long"` // per trip, whether its wait exceeds LongWait
}

// ColumnsFile is the set of columns.
type ColumnsFile struct {
	Columns []Column `json:"columns"`
}

// PriceRequest is the input of one pricing round.
type PriceRequest struct {
	Short     []float64 `json:"short"`
	Long      []float64 `json:"long"`
	Forbidden []int     `json:"forbidden"` // requests that may not be served
}

// PriceResponse is the best chain of every shift.
type PriceResponse struct {
	Chains []PricedChain `json:"chains"`
}

// ColumnOf replays a chain and records which trips are long.
func ColumnOf(in *Instance, t *Travel, c Chain) (Column, error) {
	stops, err := Replay(in, t, c)
	if err != nil {
		return Column{}, err
	}
	col := Column{Shift: c.Shift, Trips: append([]int(nil), c.Trips...)}
	for _, st := range stops {
		col.Long = append(col.Long, st.Wait > in.Rules.LongWait)
	}
	return col, nil
}

// PriceAll prices every shift.
func PriceAll(in *Instance, t *Travel, req PriceRequest) (PriceResponse, error) {
	p, err := NewPricer(in, t)
	if err != nil {
		return PriceResponse{}, err
	}
	n := len(in.Requests)
	if len(req.Short) != n || len(req.Long) != n {
		return PriceResponse{}, fmt.Errorf("pricing weights: got %d short and %d long, want %d", len(req.Short), len(req.Long), n)
	}
	w := Weights{Short: append([]float64(nil), req.Short...), Long: append([]float64(nil), req.Long...)}
	for _, j := range req.Forbidden {
		if j < 0 || j >= n {
			return PriceResponse{}, fmt.Errorf("forbidden request %d out of range", j)
		}
		w.Short[j], w.Long[j] = negInf/4, negInf/4
	}
	var out PriceResponse
	for s := range in.Shifts {
		c, err := p.PriceShift(s, w)
		if err != nil {
			return PriceResponse{}, err
		}
		out.Chains = append(out.Chains, c)
	}
	return out, nil
}

// WriteJSON writes v as indented JSON.
func WriteJSON(path string, v any) error {
	data, err := json.MarshalIndent(v, "", " ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, append(data, '\n'), 0o644)
}

// ReadJSON reads JSON into v.
func ReadJSON(path string, v any) error {
	data, err := os.ReadFile(path)
	if err != nil {
		return err
	}
	return json.Unmarshal(data, v)
}
