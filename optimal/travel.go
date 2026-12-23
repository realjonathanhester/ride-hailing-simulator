package optimal

import (
	"bufio"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"os"
)

// Cost is one OSRM /table result, rounded to whole seconds and meters.
type Cost struct {
	Duration int64
	Distance int64
}

const missing = int64(-1)

// Travel holds the saved travel times and distances the solver and the
// checker use. Every value is an OSRM /table duration or distance.
type Travel struct {
	Requests []string // request ids, in matrix order
	Shifts   []string // shift ids, in matrix order
	origins  map[Point]int32
	sources  map[Point]int32 // trip destinations and shift starts
	originOf []int32         // per request
	destOf   []int32         // per request
	startOf  []int32         // per shift
	trip     []Cost          // per request
	matrix   []Cost          // sources x origins, row-major
	nOrigins int
}

// NewTravel builds an empty table for the instance.
func NewTravel(in *Instance) *Travel {
	t := &Travel{origins: map[Point]int32{}, sources: map[Point]int32{}, trip: make([]Cost, len(in.Requests))}
	for i := range t.trip {
		t.trip[i] = Cost{missing, missing}
	}
	originIndex := func(p Point) int32 {
		if k, ok := t.origins[p]; ok {
			return k
		}
		k := int32(len(t.origins))
		t.origins[p] = k
		return k
	}
	sourceIndex := func(p Point) int32 {
		if k, ok := t.sources[p]; ok {
			return k
		}
		k := int32(len(t.sources))
		t.sources[p] = k
		return k
	}
	for _, r := range in.Requests {
		t.Requests = append(t.Requests, r.ID)
		t.originOf = append(t.originOf, originIndex(r.Origin))
		t.destOf = append(t.destOf, sourceIndex(r.Dest))
	}
	for _, s := range in.Shifts {
		t.Shifts = append(t.Shifts, s.ID)
		t.startOf = append(t.startOf, sourceIndex(s.Start))
	}
	t.nOrigins = len(t.origins)
	t.matrix = make([]Cost, len(t.sources)*t.nOrigins)
	for i := range t.matrix {
		t.matrix[i] = Cost{missing, missing}
	}
	return t
}

// Set stores the cost from one point to another, wherever the points are used.
func (t *Travel) Set(from, to Point, c Cost) {
	o, okTo := t.origins[to]
	s, okFrom := t.sources[from]
	if okTo && okFrom {
		t.matrix[int(s)*t.nOrigins+int(o)] = c
	}
}

// SetTrip stores the trip cost of request i.
func (t *Travel) SetTrip(i int, c Cost) { t.trip[i] = c }

// Trip returns the cost from request i's origin to its destination.
func (t *Travel) Trip(i int) (Cost, error) {
	c := t.trip[i]
	if c.Duration == missing {
		return c, fmt.Errorf("travel times: no trip cost for request %s", t.Requests[i])
	}
	return c, nil
}

// FromPrevious returns the cost from request i's destination to request j's origin.
func (t *Travel) FromPrevious(i, j int) (Cost, error) {
	c := t.matrix[int(t.destOf[i])*t.nOrigins+int(t.originOf[j])]
	if c.Duration == missing {
		return c, fmt.Errorf("travel times: no cost from the destination of %s to the origin of %s", t.Requests[i], t.Requests[j])
	}
	return c, nil
}

// FromShift returns the cost from shift s's start to request j's origin.
func (t *Travel) FromShift(s, j int) (Cost, error) {
	c := t.matrix[int(t.startOf[s])*t.nOrigins+int(t.originOf[j])]
	if c.Duration == missing {
		return c, fmt.Errorf("travel times: no cost from the start of %s to the origin of %s", t.Shifts[s], t.Requests[j])
	}
	return c, nil
}

// Missing counts the needed costs that are not stored: trip costs, costs
// from trip destinations to origins, and costs from shift starts to origins.
func (t *Travel) Missing() int {
	n := 0
	for i := range t.trip {
		if t.trip[i].Duration == missing {
			n++
		}
		for j := range t.originOf {
			if t.matrix[int(t.destOf[i])*t.nOrigins+int(t.originOf[j])].Duration == missing {
				n++
			}
		}
	}
	for s := range t.startOf {
		for j := range t.originOf {
			if t.matrix[int(t.startOf[s])*t.nOrigins+int(t.originOf[j])].Duration == missing {
				n++
			}
		}
	}
	return n
}

// CheckInstance verifies that the table was built for this instance.
func (t *Travel) CheckInstance(in *Instance) error {
	if len(t.Requests) != len(in.Requests) || len(t.Shifts) != len(in.Shifts) {
		return fmt.Errorf("travel times: built for %d requests and %d shifts, instance has %d and %d", len(t.Requests), len(t.Shifts), len(in.Requests), len(in.Shifts))
	}
	for i, r := range in.Requests {
		if t.Requests[i] != r.ID {
			return fmt.Errorf("travel times: request %d is %s, instance has %s", i, t.Requests[i], r.ID)
		}
	}
	for i, s := range in.Shifts {
		if t.Shifts[i] != s.ID {
			return fmt.Errorf("travel times: shift %d is %s, instance has %s", i, t.Shifts[i], s.ID)
		}
	}
	return nil
}

var travelMagic = [8]byte{'R', 'H', 'S', 'O', 'P', 'T', '1', 10}

func writeStrings(w io.Writer, values []string) error {
	if err := binary.Write(w, binary.LittleEndian, uint32(len(values))); err != nil {
		return err
	}
	for _, v := range values {
		if err := binary.Write(w, binary.LittleEndian, uint16(len(v))); err != nil {
			return err
		}
		if _, err := io.WriteString(w, v); err != nil {
			return err
		}
	}
	return nil
}

func readStrings(r io.Reader) ([]string, error) {
	var n uint32
	if err := binary.Read(r, binary.LittleEndian, &n); err != nil {
		return nil, err
	}
	out := make([]string, n)
	for i := range out {
		var l uint16
		if err := binary.Read(r, binary.LittleEndian, &l); err != nil {
			return nil, err
		}
		b := make([]byte, l)
		if _, err := io.ReadFull(r, b); err != nil {
			return nil, err
		}
		out[i] = string(b)
	}
	return out, nil
}

func writeCosts(w io.Writer, costs []Cost) error {
	buf := make([]byte, 0, 16*1024)
	for _, c := range costs {
		var b [16]byte
		binary.LittleEndian.PutUint64(b[0:], uint64(c.Duration))
		binary.LittleEndian.PutUint64(b[8:], uint64(c.Distance))
		buf = append(buf, b[:]...)
		if len(buf) >= 16*1024 {
			if _, err := w.Write(buf); err != nil {
				return err
			}
			buf = buf[:0]
		}
	}
	_, err := w.Write(buf)
	return err
}

func readCosts(r io.Reader, costs []Cost) error {
	buf := make([]byte, 16*1024)
	i := 0
	for i < len(costs) {
		n := min(len(buf), 16*(len(costs)-i))
		if _, err := io.ReadFull(r, buf[:n]); err != nil {
			return err
		}
		for k := 0; k < n; k += 16 {
			costs[i] = Cost{int64(binary.LittleEndian.Uint64(buf[k:])), int64(binary.LittleEndian.Uint64(buf[k+8:]))}
			i++
		}
	}
	return nil
}

// Save writes the table. The file is written next to path and renamed, so a
// stopped build never leaves a half-written table at path.
func (t *Travel) Save(path string) error {
	tmp := path + ".partial"
	f, err := os.Create(tmp)
	if err != nil {
		return err
	}
	w := bufio.NewWriterSize(f, 1<<20)
	_, err = w.Write(travelMagic[:])
	steps := []func() error{
		func() error { return writeStrings(w, t.Requests) },
		func() error { return writeStrings(w, t.Shifts) },
		func() error { return binary.Write(w, binary.LittleEndian, uint32(len(t.origins))) },
		func() error { return binary.Write(w, binary.LittleEndian, uint32(len(t.sources))) },
	}
	for _, step := range steps {
		if err == nil {
			err = step()
		}
	}
	writePoints := func(m map[Point]int32) {
		list := make([]Point, len(m))
		for p, k := range m {
			list[k] = p
		}
		for _, p := range list {
			if err == nil {
				err = binary.Write(w, binary.LittleEndian, [2]int64{p.Lat, p.Lng})
			}
		}
	}
	writePoints(t.origins)
	writePoints(t.sources)
	lists := [][]int32{t.originOf, t.destOf, t.startOf}
	for _, list := range lists {
		if err == nil {
			err = binary.Write(w, binary.LittleEndian, list)
		}
	}
	if err == nil {
		err = writeCosts(w, t.trip)
	}
	if err == nil {
		err = writeCosts(w, t.matrix)
	}
	if ferr := w.Flush(); err == nil {
		err = ferr
	}
	if cerr := f.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		os.Remove(tmp)
		return err
	}
	return os.Rename(tmp, path)
}

// LoadTravel reads a table written by Save.
func LoadTravel(path string) (*Travel, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	r := bufio.NewReaderSize(f, 1<<20)
	var magic [8]byte
	if _, err := io.ReadFull(r, magic[:]); err != nil {
		return nil, err
	}
	if magic != travelMagic {
		return nil, fmt.Errorf("%s: not a saved travel-time table", path)
	}
	t := &Travel{origins: map[Point]int32{}, sources: map[Point]int32{}}
	if t.Requests, err = readStrings(r); err != nil {
		return nil, err
	}
	if t.Shifts, err = readStrings(r); err != nil {
		return nil, err
	}
	var nOrigins, nSources uint32
	if err := binary.Read(r, binary.LittleEndian, &nOrigins); err != nil {
		return nil, err
	}
	if err := binary.Read(r, binary.LittleEndian, &nSources); err != nil {
		return nil, err
	}
	t.nOrigins = int(nOrigins)
	readPoints := func(m map[Point]int32, n int) error {
		for k := 0; k < n; k++ {
			var p [2]int64
			if err := binary.Read(r, binary.LittleEndian, &p); err != nil {
				return err
			}
			m[Point{p[0], p[1]}] = int32(k)
		}
		return nil
	}
	if err := readPoints(t.origins, int(nOrigins)); err != nil {
		return nil, err
	}
	if err := readPoints(t.sources, int(nSources)); err != nil {
		return nil, err
	}
	t.originOf = make([]int32, len(t.Requests))
	t.destOf = make([]int32, len(t.Requests))
	t.startOf = make([]int32, len(t.Shifts))
	for _, list := range [][]int32{t.originOf, t.destOf, t.startOf} {
		if err := binary.Read(r, binary.LittleEndian, list); err != nil {
			return nil, err
		}
	}
	t.trip = make([]Cost, len(t.Requests))
	if err := readCosts(r, t.trip); err != nil {
		return nil, err
	}
	t.matrix = make([]Cost, int(nSources)*int(nOrigins))
	if err := readCosts(r, t.matrix); err != nil {
		return nil, err
	}
	return t, nil
}

type cacheLine struct {
	Kind string   `json:"k"`
	From [2]int64 `json:"f"`
	To   [2]int64 `json:"t"`
	Cost *struct {
		D int64 `json:"d"`
		M int64 `json:"m"`
	} `json:"c"`
}

// ReadOSRMCache reads cost lines from an OSRM cache file written by
// routing/osrm, without modifying it. Lines that do not parse (a torn line
// from an interrupted run) are skipped. Later lines replace earlier ones.
func ReadOSRMCache(path string, visit func(from, to Point, c Cost)) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	scanner := bufio.NewScanner(f)
	scanner.Buffer(make([]byte, 1<<20), 64<<20)
	for scanner.Scan() {
		var line cacheLine
		if err := json.Unmarshal(scanner.Bytes(), &line); err != nil {
			continue
		}
		if line.Kind != "c" || line.Cost == nil {
			continue
		}
		visit(Point{line.From[0], line.From[1]}, Point{line.To[0], line.To[1]}, Cost{line.Cost.D, line.Cost.M})
	}
	return scanner.Err()
}
