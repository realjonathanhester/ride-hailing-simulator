package tests

import (
	"encoding/json"
	"fmt"
	"strconv"
	"strings"
	"testing"

	"github.com/realjonathanhester/ride-hailing-simulator/viewer"
)

// memoryTables serves hand-written output tables, so a test can state exactly
// which plan_updated rows a car has.
type memoryTables map[string]viewer.Table

func (m memoryTables) ReadTable(name string) (viewer.Table, error) { return m[name], nil }

func planCell(stops ...string) string {
	var cells []string
	for _, stop := range stops { // "pickup A" or "dropoff A"
		kind, id, _ := strings.Cut(stop, " ")
		cells = append(cells, fmt.Sprintf(`{"request_id":%q,"type":%q,"lat":30.1,"lng":-97.7,"eta_at":%d}`, id, kind, 1000))
	}
	return "[" + strings.Join(cells, ",") + "]"
}

// decisionRun is a run whose log holds: plain assignments, a forward dispatch
// (car C1 carries A and is given B, so it drops A off first), and request R
// moving C2 to C3 and back to C2.
func decisionRun(t *testing.T) *viewer.Run {
	t.Helper()
	event := func(at int, car, action, request, plan string) viewer.Row {
		return viewer.Row{"supply_id": car, "at": strconv.Itoa(at), "action": action, "request_id": request, "plan": plan, "lat": "30.1", "lng": "-97.7"}
	}
	reader := memoryTables{
		viewer.TableTrips: {
			{"request_id": "A", "status": "completed", "supply_id": "C1", "assigned_at": "100"},
			{"request_id": "B", "status": "completed", "supply_id": "C1", "assigned_at": "300"},
			{"request_id": "R", "status": "completed", "supply_id": "C2", "assigned_at": "170"},
		},
		viewer.TableSupplyEvents: {
			event(100, "C1", "plan_updated", "", planCell("pickup A", "dropoff A")),
			event(100, "C2", "plan_updated", "", planCell("pickup R", "dropoff R")),
			event(150, "C2", "stop_removed", "R", ""),
			event(160, "C3", "plan_updated", "", planCell("pickup R", "dropoff R")),
			event(165, "C3", "stop_removed", "R", ""),
			event(170, "C2", "plan_updated", "", planCell("pickup R", "dropoff R")),
			event(200, "C1", "pickup", "A", ""),
			// Already aboard A: the plan drops A off, then picks B up.
			event(300, "C1", "plan_updated", "", planCell("dropoff A", "pickup B", "dropoff B")),
			// The same plan sent again adds nothing new, so it is not a decision.
			event(310, "C1", "plan_updated", "", planCell("dropoff A", "pickup B", "dropoff B")),
		},
		viewer.TableSupplySummary: {{"supply_id": "C1"}, {"supply_id": "C2"}, {"supply_id": "C3"}},
		viewer.TableRunSummary:    {{}},
		viewer.TableRunMetadata:   {{"settings": "{}", "simulation_start_at": "0", "simulation_end_at": "1000"}},
	}
	run, err := viewer.LoadRun(reader)
	if err != nil {
		t.Fatal(err)
	}
	return run
}

type decisionsResponse struct {
	Total     int `json:"total"`
	Decisions []struct {
		Index           int    `json:"index"`
		At              int64  `json:"at"`
		SupplyID        string `json:"supply_id"`
		RequestID       string `json:"request_id"`
		ForwardDispatch bool   `json:"forward_dispatch"`
		ReassignedFrom  string `json:"reassigned_from"`
		CurrentDropoffs []struct {
			RequestID string `json:"request_id"`
		} `json:"current_dropoffs"`
	} `json:"decisions"`
}

func TestDecisionsListEachRequestNewToACarPlanInTimeOrder(t *testing.T) {
	server := serve(t, viewer.Config{Run: decisionRun(t)})
	var response decisionsResponse
	assertEquals(t, strconv.Itoa(get(t, server.URL+"/api/decisions", &response)), "200")
	var got []string
	for _, d := range response.Decisions {
		got = append(got, fmt.Sprintf("%d:%d:%s:%s:%t:%s", d.Index, d.At, d.SupplyID, d.RequestID, d.ForwardDispatch, d.ReassignedFrom))
	}
	assertEquals(t, strings.Join(got, " "), strings.Join([]string{
		"1:100:C1:A:false:", "2:100:C2:R:false:", "3:160:C3:R:false:C2", "4:170:C2:R:false:C3", "5:300:C1:B:true:",
	}, " "))
	assertEquals(t, strconv.Itoa(response.Total), "5")
	forward := response.Decisions[4]
	assertEquals(t, strconv.Itoa(len(forward.CurrentDropoffs)), "1")
	assertEquals(t, forward.CurrentDropoffs[0].RequestID, "A")
}

func TestDecisionsForASingleTripAreNotForwardDispatch(t *testing.T) {
	run := simulateForViewer(t, "base_default", "one_car_at_kezar_stadium", "single_trip")
	server := serve(t, viewer.Config{Run: run})
	var response decisionsResponse
	get(t, server.URL+"/api/decisions", &response)
	assertEquals(t, strconv.Itoa(response.Total), "1")
	assertEquals(t, response.Decisions[0].RequestID, "kezar_stadium_to_coit_tower")
	assertEquals(t, strconv.FormatBool(response.Decisions[0].ForwardDispatch), "false")
}

func TestTripViewListsCurrentDropoffsOfForwardDispatch(t *testing.T) {
	server := serve(t, viewer.Config{Run: decisionRun(t)})
	_, forward := fetchBody(t, server.URL+"/api/trips/B", "")
	var trip struct {
		CurrentDropoffs []struct {
			RequestID string  `json:"request_id"`
			Lat       float64 `json:"lat"`
			EtaAt     int64   `json:"eta_at"`
		} `json:"current_dropoffs"`
	}
	if err := json.Unmarshal(forward, &trip); err != nil {
		t.Fatal(err)
	}
	assertEquals(t, strconv.Itoa(len(trip.CurrentDropoffs)), "1")
	assertEquals(t, trip.CurrentDropoffs[0].RequestID+" "+strconv.FormatInt(trip.CurrentDropoffs[0].EtaAt, 10), "A 1000")
	// A car that goes straight to the pickup has none, and the field is an empty list, not null.
	_, straight := fetchBody(t, server.URL+"/api/trips/A", "")
	if !strings.Contains(string(straight), `"current_dropoffs":[]`) {
		t.Errorf("trip A should list no current dropoffs, got %s", straight)
	}
}
