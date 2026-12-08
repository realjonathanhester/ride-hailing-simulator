package dispatch

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"

	"github.com/BurntSushi/toml"
)

// Config is the resolved [dispatch] table of the matching_config file, with
// defaults filled in. See docs/spec.md, Configuration.
type Config struct {
	CostModel                          string  `toml:"cost_model" json:"cost_model"`
	RiderValuePerHour                  float64 `toml:"rider_value_per_hour" json:"rider_value_per_hour"`
	DriverCostPerHour                  float64 `toml:"driver_cost_per_hour" json:"driver_cost_per_hour"`
	ReassignmentHysteresisDollars      float64 `toml:"reassignment_hysteresis_dollars" json:"reassignment_hysteresis_dollars"`
	Fidelity                           string  `toml:"fidelity" json:"fidelity"`
	RoutingCallCost                    Dollars `toml:"routing_call_cost" json:"routing_call_cost"`
	RoutingRequestCost                 float64 `toml:"routing_request_cost" json:"routing_request_cost"`
	CacheScope                         string  `toml:"cache_scope" json:"cache_scope"`
	CacheTimeBucketSeconds             int64   `toml:"cache_time_bucket_seconds" json:"cache_time_bucket_seconds"`
	OpenCandidateLimit                 int     `toml:"open_candidate_limit" json:"open_candidate_limit"`
	BusyCandidateLimit                 int     `toml:"busy_candidate_limit" json:"busy_candidate_limit"`
	CandidateRadiusMeters              int64   `toml:"candidate_radius_meters" json:"candidate_radius_meters"`
	GridCellMeters                     int64   `toml:"grid_cell_meters" json:"grid_cell_meters"`
	LowerBoundSpeedMetersPerSecond     float64 `toml:"lower_bound_speed_meters_per_second" json:"lower_bound_speed_meters_per_second"`
	EstimateSpeedMetersPerSecond       float64 `toml:"estimate_speed_meters_per_second" json:"estimate_speed_meters_per_second"`
	EstimateDetourFactor               float64 `toml:"estimate_detour_factor" json:"estimate_detour_factor"`
	SupplyRadiusMeters                 int64   `toml:"supply_radius_meters" json:"supply_radius_meters"`
	SupplySoonSeconds                  int64   `toml:"supply_soon_seconds" json:"supply_soon_seconds"`
	BusySoonWeight                     float64 `toml:"busy_soon_weight" json:"busy_soon_weight"`
	DemandHistorySeconds               int64   `toml:"demand_history_seconds" json:"demand_history_seconds"`
	DemandHorizonSeconds               int64   `toml:"demand_horizon_seconds" json:"demand_horizon_seconds"`
	SupplyRatioReference               float64 `toml:"supply_ratio_reference" json:"supply_ratio_reference"`
	SupplyRatioExponent                float64 `toml:"supply_ratio_exponent" json:"supply_ratio_exponent"`
	SupplyScaleMin                     float64 `toml:"supply_scale_min" json:"supply_scale_min"`
	SupplyScaleMax                     float64 `toml:"supply_scale_max" json:"supply_scale_max"`
	ForwardDispatchEnabled             bool    `toml:"forward_dispatch_enabled" json:"forward_dispatch_enabled"`
	ForwardDispatchMaxRemainingSeconds int64   `toml:"forward_dispatch_max_remaining_seconds" json:"forward_dispatch_max_remaining_seconds"`
	ForwardDispatchMaxChain            int     `toml:"forward_dispatch_max_chain" json:"forward_dispatch_max_chain"`
	ForwardDispatchMaxExtraWaitSeconds int64   `toml:"forward_dispatch_max_extra_wait_seconds" json:"forward_dispatch_max_extra_wait_seconds"`
	LockForwardDispatch                bool    `toml:"lock_forward_dispatch" json:"lock_forward_dispatch"`
	AuditRegret                        bool    `toml:"audit_regret" json:"audit_regret"`

	// Supply repositioning (docs/spec.md, Repositioning). Off by default; opt
	// in with reposition_enabled = true. When it is on, the other reposition
	// defaults are the locked tuned settings (reposition_wait_saved_seconds 600).
	// These fields are left out of the canonical JSON, and so of the config
	// hash and dispatch_config.json, while reposition_enabled is false, so
	// runs that switch repositioning off keep the bytes and hash of runs from
	// before repositioning existed.
	RepositionEnabled           bool    `toml:"reposition_enabled" json:"-"`
	RepositionZoneMeters        int64   `toml:"reposition_zone_meters" json:"-"`
	RepositionMaxMeters         int64   `toml:"reposition_max_meters" json:"-"`
	RepositionMaxSeconds        int64   `toml:"reposition_max_seconds" json:"-"`
	RepositionCooldownSeconds   int64   `toml:"reposition_cooldown_seconds" json:"-"`
	RepositionHysteresisDollars float64 `toml:"reposition_hysteresis_dollars" json:"-"`
	RepositionMinGapRequests    float64 `toml:"reposition_min_gap_requests" json:"-"`
	RepositionMinIdleSeconds    int64   `toml:"reposition_min_idle_seconds" json:"-"`
	RepositionCompliance        float64 `toml:"reposition_compliance" json:"-"`
	RepositionWaitSavedSeconds  float64 `toml:"reposition_wait_saved_seconds" json:"-"`

	// Batch assignment (docs/spec.md, Batch assignment). Off by default. When
	// on, requests wait for the core's batch ticks (batch_matching_interval_seconds)
	// and are assigned jointly at each tick. Left out of the canonical JSON,
	// and so of the config hash, while false.
	BatchAssignmentEnabled bool `toml:"batch_assignment_enabled" json:"-"`

	// Reassignment mode (docs/spec.md, Reassignment mode). Only matters when the
	// core setting reassignment_enabled is true. "re_decide_all" (default)
	// re-decides every assigned request against all candidates on supply_online
	// and batch_tick. "new_car_only" re-decides assigned requests on
	// supply_online against the car that just came online only; batch_tick is
	// unchanged. Left out of the canonical JSON, and so of the config hash,
	// while it is the default.
	ReassignmentMode string `toml:"reassignment_mode" json:"-"`
}

// Reassignment modes.
const (
	ReassignmentReDecideAll = "re_decide_all"
	ReassignmentNewCarOnly  = "new_car_only"
)

// repositionJSON is the reposition part of the canonical JSON, written only
// when repositioning is on.
type repositionJSON struct {
	RepositionEnabled           bool    `json:"reposition_enabled"`
	RepositionZoneMeters        int64   `json:"reposition_zone_meters"`
	RepositionMaxMeters         int64   `json:"reposition_max_meters"`
	RepositionMaxSeconds        int64   `json:"reposition_max_seconds"`
	RepositionCooldownSeconds   int64   `json:"reposition_cooldown_seconds"`
	RepositionHysteresisDollars float64 `json:"reposition_hysteresis_dollars"`
	RepositionMinGapRequests    float64 `json:"reposition_min_gap_requests"`
	RepositionMinIdleSeconds    int64   `json:"reposition_min_idle_seconds"`
	RepositionCompliance        float64 `json:"reposition_compliance"`
	RepositionWaitSavedSeconds  float64 `json:"reposition_wait_saved_seconds"`
}

// configFields is Config without its methods, for plain JSON encoding.
type configFields Config

// MarshalJSON writes the config fields in order, then the reposition
// fields only when repositioning is on, then batch_assignment_enabled only
// when batch assignment is on, then reassignment_mode only when it is not
// the default.
func (c Config) MarshalJSON() ([]byte, error) {
	out, err := json.Marshal(configFields(c))
	if err != nil {
		return nil, err
	}
	appendObject := func(extra []byte) {
		out = append(append(out[:len(out)-1], ','), extra[1:]...)
	}
	if c.RepositionEnabled {
		extra, err := json.Marshal(repositionJSON{c.RepositionEnabled, c.RepositionZoneMeters, c.RepositionMaxMeters, c.RepositionMaxSeconds,
			c.RepositionCooldownSeconds, c.RepositionHysteresisDollars, c.RepositionMinGapRequests, c.RepositionMinIdleSeconds,
			c.RepositionCompliance, c.RepositionWaitSavedSeconds})
		if err != nil {
			return nil, err
		}
		appendObject(extra)
	}
	if c.BatchAssignmentEnabled {
		appendObject([]byte(`{"batch_assignment_enabled":true}`))
	}
	if c.ReassignmentMode != "" && c.ReassignmentMode != ReassignmentReDecideAll {
		extra, err := json.Marshal(map[string]string{"reassignment_mode": c.ReassignmentMode})
		if err != nil {
			return nil, err
		}
		appendObject(extra)
	}
	return out, nil
}

// Dollars is a float64 that may be +Inf (fidelity bound_only). It is written
// to JSON as a number, or as the string "+Inf".
type Dollars float64

// MarshalJSON keeps the resolved config valid JSON when the cost is +Inf.
func (d Dollars) MarshalJSON() ([]byte, error) {
	if math.IsInf(float64(d), 1) {
		return []byte(`"+Inf"`), nil
	}
	return json.Marshal(float64(d))
}

// fidelityCosts maps each fidelity preset to its routing_call_cost.
var fidelityCosts = map[string]float64{
	"bound_only": math.Inf(1),
	"low":        0.05,
	"medium":     0.005,
	"high":       0.001,
	"exact":      0,
}

// DefaultConfig returns the proposed defaults from docs/spec.md.
func DefaultConfig() Config {
	return Config{
		CostModel:                          "two_rate",
		RiderValuePerHour:                  20,
		DriverCostPerHour:                  6,
		ReassignmentHysteresisDollars:      0.50,
		ReassignmentMode:                   ReassignmentReDecideAll,
		Fidelity:                           "high",
		RoutingCallCost:                    0.001,
		RoutingRequestCost:                 0,
		CacheScope:                         "run",
		CacheTimeBucketSeconds:             0,
		OpenCandidateLimit:                 12,
		BusyCandidateLimit:                 6,
		CandidateRadiusMeters:              15000,
		GridCellMeters:                     500,
		LowerBoundSpeedMetersPerSecond:     33.5,
		EstimateSpeedMetersPerSecond:       10.0,
		EstimateDetourFactor:               1.3,
		SupplyRadiusMeters:                 1500,
		SupplySoonSeconds:                  300,
		BusySoonWeight:                     0.5,
		DemandHistorySeconds:               900,
		DemandHorizonSeconds:               900,
		SupplyRatioReference:               1.0,
		SupplyRatioExponent:                1.0,
		SupplyScaleMin:                     0.25,
		SupplyScaleMax:                     1.0,
		ForwardDispatchEnabled:             true,
		ForwardDispatchMaxRemainingSeconds: 900,
		ForwardDispatchMaxChain:            1,
		ForwardDispatchMaxExtraWaitSeconds: 600,
		RepositionEnabled:                  false,
		RepositionZoneMeters:               1500,
		RepositionMaxMeters:                3000,
		RepositionMaxSeconds:               600,
		RepositionCooldownSeconds:          300,
		RepositionHysteresisDollars:        0.50,
		RepositionMinGapRequests:           1,
		RepositionMinIdleSeconds:           0,
		RepositionCompliance:               1.0,
		RepositionWaitSavedSeconds:         600,
	}
}

// parseConfig reads the [dispatch] table. Empty input means defaults.
// Unknown keys are an error. An explicit routing_call_cost overrides the
// fidelity preset.
func parseConfig(data []byte) (Config, error) {
	file := struct {
		Dispatch Config `toml:"dispatch"`
	}{Dispatch: DefaultConfig()}
	if len(bytes.TrimSpace(data)) > 0 {
		meta, err := toml.Decode(string(data), &file)
		if err != nil {
			return Config{}, fmt.Errorf("dispatch config: %w", err)
		}
		if undecoded := meta.Undecoded(); len(undecoded) > 0 {
			return Config{}, fmt.Errorf("dispatch config: unknown settings %v", undecoded)
		}
		cost, preset := fidelityCosts[file.Dispatch.Fidelity]
		if !preset {
			return Config{}, fmt.Errorf("dispatch config: unknown fidelity %q", file.Dispatch.Fidelity)
		}
		if !meta.IsDefined("dispatch", "routing_call_cost") {
			file.Dispatch.RoutingCallCost = Dollars(cost)
		}
	}
	c := file.Dispatch
	switch {
	case c.CostModel != "two_rate":
		return Config{}, fmt.Errorf("dispatch config: cost_model %q is not implemented (two_rate only)", c.CostModel)
	case c.ReassignmentMode != ReassignmentReDecideAll && c.ReassignmentMode != ReassignmentNewCarOnly:
		return Config{}, fmt.Errorf("dispatch config: reassignment_mode must be re_decide_all or new_car_only, got %q", c.ReassignmentMode)
	case c.CacheScope != "run" && c.CacheScope != "cycle":
		return Config{}, fmt.Errorf("dispatch config: cache_scope must be run or cycle, got %q", c.CacheScope)
	case c.RiderValuePerHour < 0 || c.DriverCostPerHour < 0 || c.ReassignmentHysteresisDollars < 0 ||
		c.RoutingCallCost < 0 || c.RoutingRequestCost < 0 || c.BusySoonWeight < 0:
		return Config{}, fmt.Errorf("dispatch config: dollar rates and weights must not be negative")
	case c.LowerBoundSpeedMetersPerSecond <= 0 || c.EstimateSpeedMetersPerSecond <= 0 || c.EstimateDetourFactor <= 0:
		return Config{}, fmt.Errorf("dispatch config: speeds and the detour factor must be positive")
	case c.GridCellMeters <= 0 || c.CandidateRadiusMeters < 0 || c.SupplyRadiusMeters < 0:
		return Config{}, fmt.Errorf("dispatch config: grid_cell_meters must be positive and radii not negative")
	case c.OpenCandidateLimit < 0 || c.BusyCandidateLimit < 0 || c.ForwardDispatchMaxChain < 0:
		return Config{}, fmt.Errorf("dispatch config: candidate limits must not be negative")
	case c.CacheTimeBucketSeconds < 0 || c.SupplySoonSeconds < 0 || c.DemandHistorySeconds < 0 || c.DemandHorizonSeconds < 0 ||
		c.ForwardDispatchMaxRemainingSeconds < 0 || c.ForwardDispatchMaxExtraWaitSeconds < 0:
		return Config{}, fmt.Errorf("dispatch config: time settings must not be negative")
	case c.RepositionZoneMeters <= 0 || c.RepositionMaxMeters < 0 || c.RepositionMaxSeconds < 0 || c.RepositionCooldownSeconds < 0 ||
		c.RepositionMinIdleSeconds < 0 || c.RepositionHysteresisDollars < 0 || c.RepositionWaitSavedSeconds < 0:
		return Config{}, fmt.Errorf("dispatch config: reposition_zone_meters must be positive and the other reposition settings not negative")
	case c.RepositionCompliance < 0 || c.RepositionCompliance > 1:
		return Config{}, fmt.Errorf("dispatch config: reposition_compliance must be between 0 and 1")
	case c.SupplyRatioReference <= 0 || c.SupplyScaleMin <= 0 || c.SupplyScaleMax < c.SupplyScaleMin:
		return Config{}, fmt.Errorf("dispatch config: supply_ratio_reference and supply_scale_min must be positive, and supply_scale_max at least supply_scale_min")
	}
	return c, nil
}

// canonicalJSON is the resolved config as JSON in field order; its SHA-256
// is the config hash.
func (c Config) canonicalJSON() []byte {
	data, err := json.Marshal(c)
	if err != nil {
		panic(err) // every field is a plain value
	}
	return data
}

func (c Config) sha256() string {
	sum := sha256.Sum256(c.canonicalJSON())
	return hex.EncodeToString(sum[:])
}
