//go:build cheesecake

package clockmatrix

import (
	"encoding/json"
	"testing"
)

func TestAmbientLevelRunsFromTheMinimumToTheMaximum(t *testing.T) {
	for _, c := range []struct{ raw, minBrt, want int }{
		{-5, 20, 20}, {0, 20, 20}, {400, 20, 100}, {800, 20, 180}, {5000, 20, 180},
		{0, 1, 1}, {800, 1, 180}, {0, autoMaxBrt, autoMaxBrt}, {800, autoMaxBrt, autoMaxBrt},
	} {
		if got := ambientLevel(c.raw, c.minBrt, autoMaxBrt); got != c.want {
			t.Errorf("ambientLevel(%d, %d) = %d, want %d", c.raw, c.minBrt, got, c.want)
		}
	}
}

func TestAStateFromBeforeTheMinimumStillLoads(t *testing.T) {
	var st savedState
	if err := json.Unmarshal([]byte(`{"enabled":true,"auto_brightness":false,"brightness":1}`), &st); err != nil {
		t.Fatal(err)
	}
	if !st.Enabled || st.AutoBrt || st.ManualBrt != 1 || st.MinBrt != 0 {
		t.Fatalf("got %+v", st)
	}
}

func TestTheMinimumIsAnEntityWithinItsRange(t *testing.T) {
	m := newMatrix()
	if m.minBrt != defaultMinBrt {
		t.Fatalf("minimum = %d, want %d", m.minBrt, defaultMinBrt)
	}
	found := false
	for _, e := range m.Entities() {
		found = found || e == m.numMinBrt
	}
	if !found {
		t.Fatal("the minimum is not among the entities")
	}
}
