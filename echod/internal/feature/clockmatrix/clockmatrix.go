//go:build cheesecake

// Package clockmatrix drives the Echo Dot with Clock (5th gen, cheesecake) 5x21 LED dot matrix
// plus its Timer (LED 105) and Alarm (LED 106) indicators via the kernel's led_class_frame sysfs
// interface (/sys/class/leds/*:frame_{0,1,2}), supporting AW21036, LP5036 and IS31FL3246 variants.
//
// By default it displays the live local clock (HH:MM) with ambient-light auto-brightness and
// hardware timer/alarm indicator dots. Home Assistant can also control the display via native
// ESPHome entities (on/off, auto-brightness, manual brightness, persistent text) and actions
// (display_text with optional duration in seconds, display_clear).
package clockmatrix

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"

	esphome "github.com/ygelfand/go-esphome-device"

	"github.com/HuskerMinion/techo5/echod/internal/component"
	"github.com/HuskerMinion/techo5/echod/internal/feature/busy"
	"github.com/HuskerMinion/techo5/echod/internal/feature/media"
	"github.com/HuskerMinion/techo5/echod/internal/hardware/speaker"
	"github.com/HuskerMinion/techo5/echod/internal/layout"
)

const (
	matrixCols  = 21
	matrixRows  = 5
	ambientGlob = "/sys/bus/iio/devices/iio:device*/in_intensity0_raw"

	// Auto-brightness runs from the minimum the owner chose (defaultMinBrt until then), in the dark,
	// up to autoMaxBrt at ambientFull and brighter.
	defaultMinBrt = 20
	autoMaxBrt    = 180
	ambientFull   = 800
)

type savedState struct {
	Enabled    bool   `json:"enabled"`
	AutoBrt    bool   `json:"auto_brightness"`
	ManualBrt  int    `json:"brightness"`
	MinBrt     int    `json:"min_brightness,omitempty"`
	StaticText string `json:"text,omitempty"`
}

func statePath() string {
	return filepath.Join(layout.StateDir, "clockmatrix.json")
}

func init() {
	component.Register(component.Device, Get(), component.Order(88))
}

var (
	once   sync.Once
	shared *Matrix
)

func Get() *Matrix {
	once.Do(func() { shared = newMatrix() })
	return shared
}

type Matrix struct {
	mu sync.Mutex

	enabled    bool
	autoBrt    bool
	manualBrt  int
	minBrt     int
	staticText string
	tempText   string
	tempUntil  time.Time
	scrollPos  int
	lastText   string

	swEnabled *esphome.Switch
	swAutoBrt *esphome.Switch
	numBrt    *esphome.Number
	numMinBrt *esphome.Number
	txtText   *esphome.Text
	actions   []*esphome.Action
	notifyCh  chan struct{}
}

func newMatrix() *Matrix {
	m := &Matrix{
		enabled:   true,
		autoBrt:   true,
		manualBrt: 120,
		minBrt:    defaultMinBrt,
		notifyCh:  make(chan struct{}, 1),
	}
	m.loadState()

	m.swEnabled = &esphome.Switch{
		Base: esphome.Base{
			ObjectID: "clock_display",
			Name:     "Clock display",
			Icon:     "mdi:clock-digital",
			Category: esphome.CategoryConfig,
		},
		OnCommand: func(v bool) {
			m.mu.Lock()
			m.enabled = v
			m.saveLocked()
			m.mu.Unlock()
			m.swEnabled.Set(v)
			m.wake()
		},
	}
	m.swEnabled.Set(m.enabled)

	m.swAutoBrt = &esphome.Switch{
		Base: esphome.Base{
			ObjectID: "clock_display_auto_brightness",
			Name:     "Clock display auto brightness",
			Icon:     "mdi:brightness-auto",
			Category: esphome.CategoryConfig,
		},
		OnCommand: func(v bool) {
			m.mu.Lock()
			m.autoBrt = v
			m.saveLocked()
			m.mu.Unlock()
			m.swAutoBrt.Set(v)
			m.wake()
		},
	}
	m.swAutoBrt.Set(m.autoBrt)

	m.numBrt = &esphome.Number{
		Base: esphome.Base{
			ObjectID: "clock_display_brightness",
			Name:     "Clock display brightness",
			Icon:     "mdi:brightness-6",
			Category: esphome.CategoryConfig,
		},
		Min:  1,
		Max:  255,
		Step: 1,
		Mode: esphome.NumberSlider,
		OnCommand: func(v float32) {
			b := int(v + 0.5)
			if b < 1 {
				b = 1
			}
			if b > 255 {
				b = 255
			}
			m.mu.Lock()
			m.manualBrt = b
			m.saveLocked()
			m.mu.Unlock()
			m.numBrt.Set(float32(b))
			m.wake()
		},
	}
	m.numBrt.Set(float32(m.manualBrt))

	m.numMinBrt = &esphome.Number{
		Base: esphome.Base{
			ObjectID: "clock_display_minimum_brightness",
			Name:     "Clock display minimum brightness",
			Icon:     "mdi:brightness-4",
			Category: esphome.CategoryConfig,
		},
		Min:  1,
		Max:  autoMaxBrt,
		Step: 1,
		Mode: esphome.NumberSlider,
		OnCommand: func(v float32) {
			b := min(max(int(v+0.5), 1), autoMaxBrt)
			m.mu.Lock()
			m.minBrt = b
			m.saveLocked()
			m.mu.Unlock()
			m.numMinBrt.Set(float32(b))
			m.wake()
		},
	}
	m.numMinBrt.Set(float32(m.minBrt))

	m.txtText = &esphome.Text{
		Base: esphome.Base{
			ObjectID: "clock_display_text",
			Name:     "Clock display text",
			Icon:     "mdi:message-text-clock",
		},
		MaxLength: 120,
		OnCommand: func(v string) {
			v = strings.TrimSpace(v)
			m.mu.Lock()
			m.staticText = v
			m.tempText = ""
			m.tempUntil = time.Time{}
			m.scrollPos = 0
			m.saveLocked()
			m.mu.Unlock()
			m.txtText.Set(v)
			m.wake()
		},
	}
	m.txtText.Set(m.staticText)

	m.actions = []*esphome.Action{
		{
			Name: "display_text",
			Args: []esphome.Arg{
				{Name: "text", Type: esphome.ArgString},
				{Name: "seconds", Type: esphome.ArgInt},
			},
			Run: func(c esphome.Call) (any, error) {
				txt := strings.TrimSpace(c.String("text"))
				secs := c.Int("seconds")
				m.ShowText(txt, secs)
				return nil, nil
			},
		},
		{
			Name: "display_clear",
			Run: func(c esphome.Call) (any, error) {
				m.Clear()
				return nil, nil
			},
		},
	}

	return m
}

func (m *Matrix) loadState() {
	b, err := os.ReadFile(statePath())
	if err != nil {
		return
	}
	var st savedState
	if err := json.Unmarshal(b, &st); err != nil {
		return
	}
	m.enabled = st.Enabled
	m.autoBrt = st.AutoBrt
	if st.ManualBrt >= 1 && st.ManualBrt <= 255 {
		m.manualBrt = st.ManualBrt
	}
	if st.MinBrt >= 1 && st.MinBrt <= autoMaxBrt {
		m.minBrt = st.MinBrt
	}
	m.staticText = st.StaticText
}

func (m *Matrix) saveLocked() {
	st := savedState{
		Enabled:    m.enabled,
		AutoBrt:    m.autoBrt,
		ManualBrt:  m.manualBrt,
		MinBrt:     m.minBrt,
		StaticText: m.staticText,
	}
	b, err := json.Marshal(st)
	if err != nil {
		return
	}
	p := statePath()
	_ = os.MkdirAll(filepath.Dir(p), 0o755)
	tmp := p + ".tmp"
	if err := os.WriteFile(tmp, b, 0o600); err == nil {
		_ = os.Rename(tmp, p)
	}
}

func (m *Matrix) Name() string { return "clock matrix" }

func (m *Matrix) Entities() []esphome.Entity {
	return []esphome.Entity{m.swEnabled, m.swAutoBrt, m.numBrt, m.numMinBrt, m.txtText}
}

func (m *Matrix) Actions() []*esphome.Action { return m.actions }

func (m *Matrix) wake() {
	select {
	case m.notifyCh <- struct{}{}:
	default:
	}
}

// ShowText displays txt for secs seconds (secs <= 0 sets persistent text until cleared).
func (m *Matrix) ShowText(txt string, secs int) {
	m.mu.Lock()
	if secs > 0 {
		m.tempText = txt
		m.tempUntil = time.Now().Add(time.Duration(secs) * time.Second)
	} else {
		m.staticText = txt
		m.tempText = ""
		m.tempUntil = time.Time{}
		m.saveLocked()
	}
	m.scrollPos = 0
	m.mu.Unlock()
	if secs <= 0 {
		m.txtText.Set(txt)
	}
	m.wake()
}

// Clear returns the display immediately to the live clock.
func (m *Matrix) Clear() {
	m.mu.Lock()
	m.staticText = ""
	m.tempText = ""
	m.tempUntil = time.Time{}
	m.scrollPos = 0
	m.saveLocked()
	m.mu.Unlock()
	m.txtText.Set("")
	m.wake()
}

func findFrames() ([]string, error) {
	frames := make([]string, 3)
	for i := 0; i < 3; i++ {
		matches, err := filepath.Glob(fmt.Sprintf("/sys/class/leds/*:frame_%d", i))
		if err != nil || len(matches) == 0 {
			return nil, fmt.Errorf("clock matrix: missing /sys/class/leds/*:frame_%d", i)
		}
		frames[i] = matches[0]
	}
	return frames, nil
}

func writeBrightness(frames []string, brt int) {
	if brt < 0 {
		brt = 0
	}
	if brt > 255 {
		brt = 255
	}
	s := strconv.Itoa(brt)
	for _, f := range frames {
		_ = os.WriteFile(filepath.Join(f, "brightness"), []byte(s), 0644)
	}
}

func writeGrid(frames []string, grid [matrixCols][matrixRows]uint8, timerOn, alarmOn bool) error {
	var raw [3][36]uint8
	for col := 0; col < matrixCols; col++ {
		for row := 0; row < matrixRows; row++ {
			led := col*5 + row
			slot := led + 1 // slot 0 is unconnected on cheesecake
			raw[slot/36][slot%36] = grid[col][row]
		}
	}
	if timerOn {
		raw[2][34] = 0xff
	}
	if alarmOn {
		raw[2][35] = 0xff
	}
	for i := 0; i < 3; i++ {
		var sb strings.Builder
		sb.Grow(72)
		for _, b := range raw[i] {
			fmt.Fprintf(&sb, "%02x", b)
		}
		if err := os.WriteFile(filepath.Join(frames[i], "frame"), []byte(sb.String()), 0644); err != nil {
			return err
		}
	}
	return nil
}

func readAmbientBrightness(minBrt, maxBrt int) int {
	matches, err := filepath.Glob(ambientGlob)
	if err != nil || len(matches) == 0 {
		return (minBrt + maxBrt) / 2
	}
	b, err := os.ReadFile(matches[0])
	if err != nil {
		return (minBrt + maxBrt) / 2
	}
	v, err := strconv.Atoi(strings.TrimSpace(string(b)))
	if err != nil {
		return (minBrt + maxBrt) / 2
	}
	return ambientLevel(v, minBrt, maxBrt)
}

// ambientLevel is the brightness for a raw light reading: minBrt at 0, maxBrt at ambientFull and up.
func ambientLevel(raw, minBrt, maxBrt int) int {
	raw = min(max(raw, 0), ambientFull)
	return minBrt + (raw*(maxBrt-minBrt))/ambientFull
}

func (m *Matrix) Run(ctx context.Context) error {
	frames, err := findFrames()
	if err != nil {
		slog.Info("clock matrix not present; skipping", "err", err)
		<-ctx.Done()
		return nil
	}
	slog.Info("clock matrix ready", "frame0", filepath.Base(frames[0]))

	defer func() {
		var blank [matrixCols][matrixRows]uint8
		_ = writeGrid(frames, blank, false, false)
	}()

	lastBrt := -1
	lastSnapAt := time.Time{}
	var timerOn, alarmOn bool

	// Track speaker volume/mute changes to flash a temporary volume overlay (2.5 s).
	lastVol := media.Get().Volume()
	lastMuted := media.Get().Muted()
	var volUntil time.Time

	tick := time.NewTicker(120 * time.Millisecond)
	defer tick.Stop()

	for {
		now := time.Now()
		if now.Sub(lastSnapAt) >= time.Second {
			snap := busy.Look(now)
			timerOn = !snap.NextTimer.IsZero()
			alarmOn = !snap.NextAlarm.IsZero()
			lastSnapAt = now
		}

		curVol := media.Get().Volume()
		curMuted := media.Get().Muted()
		if curVol != lastVol || curMuted != lastMuted {
			lastVol = curVol
			lastMuted = curMuted
			volUntil = now.Add(2500 * time.Millisecond)
		}

		m.mu.Lock()
		enabled := m.enabled
		autoBrt := m.autoBrt
		manualBrt := m.manualBrt
		minBrt := m.minBrt
		if m.tempText != "" && !m.tempUntil.IsZero() && now.After(m.tempUntil) {
			m.tempText = ""
			m.tempUntil = time.Time{}
			m.scrollPos = 0
		}
		activeText := m.tempText
		if activeText == "" {
			activeText = m.staticText
		}
		if activeText != m.lastText {
			m.lastText = activeText
			m.scrollPos = 0
		}
		scrollPos := m.scrollPos
		m.mu.Unlock()

		var grid [matrixCols][matrixRows]uint8
		if !enabled {
			if lastBrt != 0 {
				writeBrightness(frames, 0)
				lastBrt = 0
			}
			_ = writeGrid(frames, grid, false, false)
		} else {
			brt := manualBrt
			if autoBrt {
				brt = readAmbientBrightness(minBrt, autoMaxBrt)
			}
			if brt != lastBrt {
				writeBrightness(frames, brt)
				lastBrt = brt
			}

			if now.Before(volUntil) {
				renderVolume(&grid, curVol, curMuted)
			} else if activeText == "" {
				renderClock(&grid, now)
			} else {
				cols := renderStringColumns(activeText)
				if len(cols) <= matrixCols {
					offset := (matrixCols - len(cols)) / 2
					for x, col := range cols {
						grid[offset+x] = col
					}
				} else {
					// Smooth horizontal scroll with padding on both sides.
					pad := matrixCols
					total := pad + len(cols) + 6
					pos := scrollPos % total
					for x := 0; x < matrixCols; x++ {
						src := pos + x - pad
						if src >= 0 && src < len(cols) {
							grid[x] = cols[src]
						}
					}
					m.mu.Lock()
					m.scrollPos = (scrollPos + 1) % total
					m.mu.Unlock()
				}
			}
			_ = writeGrid(frames, grid, timerOn, alarmOn)
		}

		select {
		case <-ctx.Done():
			return nil
		case <-m.notifyCh:
		case <-tick.C:
		}
	}
}

func renderVolume(grid *[matrixCols][matrixRows]uint8, step int, muted bool) {
	var cols [][matrixRows]uint8
	if muted {
		cols = renderStringColumns("MUTE")
	} else {
		pct := 0
		if speaker.VolumeSteps > 0 {
			pct = (step*100 + speaker.VolumeSteps/2) / speaker.VolumeSteps
		}
		if pct < 0 {
			pct = 0
		}
		if pct > 100 {
			pct = 100
		}
		// 3x5 speaker glyph + 2-column gap + percentage (0%..100%, max 20 cols).
		cols = append(cols, renderStringColumns("🔊")...)
		cols = append(cols, [matrixRows]uint8{}, [matrixRows]uint8{})
		cols = append(cols, renderStringColumns(fmt.Sprintf("%d%%", pct))...)
	}
	if len(cols) > matrixCols {
		cols = cols[:matrixCols]
	}
	offset := (matrixCols - len(cols)) / 2
	for x, col := range cols {
		grid[offset+x] = col
	}
}

func renderClock(grid *[matrixCols][matrixRows]uint8, now time.Time) {
	s := now.Format("1504")
	drawClockDigit(grid, 0, rune(s[0]))
	drawClockDigit(grid, 5, rune(s[1]))
	if now.Second()%2 == 0 {
		grid[10][1] = 0xff
		grid[10][3] = 0xff
	}
	drawClockDigit(grid, 12, rune(s[2]))
	drawClockDigit(grid, 17, rune(s[3]))
}

// 4x5 clock digits (designed to fill all 21 columns cleanly: 4+1+4+1+1+1+4+1+4 = 21).
var clockDigits = map[rune][5]uint8{
	'0': {0b0110, 0b1001, 0b1001, 0b1001, 0b0110},
	'1': {0b0010, 0b0110, 0b0010, 0b0010, 0b0111},
	'2': {0b1110, 0b0001, 0b0110, 0b1000, 0b1111},
	'3': {0b1110, 0b0001, 0b0110, 0b0001, 0b1110},
	'4': {0b1001, 0b1001, 0b1111, 0b0001, 0b0001},
	'5': {0b1111, 0b1000, 0b1110, 0b0001, 0b1110},
	'6': {0b0111, 0b1000, 0b1110, 0b1001, 0b0110},
	'7': {0b1111, 0b0001, 0b0010, 0b0100, 0b0100},
	'8': {0b0110, 0b1001, 0b0110, 0b1001, 0b0110},
	'9': {0b0110, 0b1001, 0b0111, 0b0001, 0b1110},
}

func drawClockDigit(grid *[matrixCols][matrixRows]uint8, x0 int, ch rune) {
	g, ok := clockDigits[ch]
	if !ok {
		return
	}
	for row := 0; row < 5; row++ {
		for dx := 0; dx < 4; dx++ {
			if (g[row]>>(3-dx))&1 != 0 {
				grid[x0+dx][row] = 0xff
			}
		}
	}
}

// Proportional 5-row bitmap font for text/symbols (each entry is a slice of row bitmasks + width).
type glyph struct {
	w uint8
	r [5]uint8
}

var textFont = map[rune]glyph{
	' ': {2, [5]uint8{0, 0, 0, 0, 0}},
	'0': {3, [5]uint8{0b111, 0b101, 0b101, 0b101, 0b111}},
	'1': {3, [5]uint8{0b010, 0b110, 0b010, 0b010, 0b111}},
	'2': {3, [5]uint8{0b111, 0b001, 0b111, 0b100, 0b111}},
	'3': {3, [5]uint8{0b111, 0b001, 0b111, 0b001, 0b111}},
	'4': {3, [5]uint8{0b101, 0b101, 0b111, 0b001, 0b001}},
	'5': {3, [5]uint8{0b111, 0b100, 0b111, 0b001, 0b111}},
	'6': {3, [5]uint8{0b111, 0b100, 0b111, 0b101, 0b111}},
	'7': {3, [5]uint8{0b111, 0b001, 0b010, 0b010, 0b010}},
	'8': {3, [5]uint8{0b111, 0b101, 0b111, 0b101, 0b111}},
	'9': {3, [5]uint8{0b111, 0b101, 0b111, 0b001, 0b111}},
	'A': {3, [5]uint8{0b010, 0b101, 0b111, 0b101, 0b101}},
	'B': {3, [5]uint8{0b110, 0b101, 0b110, 0b101, 0b110}},
	'C': {3, [5]uint8{0b011, 0b100, 0b100, 0b100, 0b011}},
	'D': {3, [5]uint8{0b110, 0b101, 0b101, 0b101, 0b110}},
	'E': {3, [5]uint8{0b111, 0b100, 0b110, 0b100, 0b111}},
	'F': {3, [5]uint8{0b111, 0b100, 0b110, 0b100, 0b100}},
	'G': {3, [5]uint8{0b011, 0b100, 0b101, 0b101, 0b011}},
	'H': {3, [5]uint8{0b101, 0b101, 0b111, 0b101, 0b101}},
	'I': {3, [5]uint8{0b111, 0b010, 0b010, 0b010, 0b111}},
	'J': {3, [5]uint8{0b001, 0b001, 0b001, 0b101, 0b010}},
	'K': {3, [5]uint8{0b101, 0b101, 0b110, 0b101, 0b101}},
	'L': {3, [5]uint8{0b100, 0b100, 0b100, 0b100, 0b111}},
	'M': {5, [5]uint8{0b10001, 0b11011, 0b10101, 0b10001, 0b10001}},
	'N': {4, [5]uint8{0b1001, 0b1101, 0b1011, 0b1001, 0b1001}},
	'O': {3, [5]uint8{0b010, 0b101, 0b101, 0b101, 0b010}},
	'P': {3, [5]uint8{0b110, 0b101, 0b110, 0b100, 0b100}},
	'Q': {4, [5]uint8{0b0110, 0b1001, 0b1001, 0b1010, 0b0101}},
	'R': {3, [5]uint8{0b110, 0b101, 0b110, 0b101, 0b101}},
	'S': {3, [5]uint8{0b011, 0b100, 0b010, 0b001, 0b110}},
	'T': {3, [5]uint8{0b111, 0b010, 0b010, 0b010, 0b010}},
	'U': {3, [5]uint8{0b101, 0b101, 0b101, 0b101, 0b111}},
	'V': {3, [5]uint8{0b101, 0b101, 0b101, 0b101, 0b010}},
	'W': {5, [5]uint8{0b10001, 0b10001, 0b10101, 0b11011, 0b10001}},
	'X': {3, [5]uint8{0b101, 0b101, 0b010, 0b101, 0b101}},
	'Y': {3, [5]uint8{0b101, 0b101, 0b010, 0b010, 0b010}},
	'Z': {3, [5]uint8{0b111, 0b001, 0b010, 0b100, 0b111}},
	'Ä': {3, [5]uint8{0b101, 0b000, 0b111, 0b101, 0b101}},
	'Ö': {3, [5]uint8{0b101, 0b000, 0b111, 0b101, 0b111}},
	'Ü': {3, [5]uint8{0b101, 0b000, 0b101, 0b101, 0b111}},
	'ß': {3, [5]uint8{0b010, 0b101, 0b110, 0b101, 0b110}},
	':': {1, [5]uint8{0, 1, 0, 1, 0}},
	'.': {1, [5]uint8{0, 0, 0, 0, 1}},
	',': {2, [5]uint8{0, 0, 0, 0b01, 0b10}},
	'-': {3, [5]uint8{0, 0, 0b111, 0, 0}},
	'+': {3, [5]uint8{0, 0b010, 0b111, 0b010, 0}},
	'!': {1, [5]uint8{1, 1, 1, 0, 1}},
	'?': {3, [5]uint8{0b110, 0b001, 0b010, 0b000, 0b010}},
	'/': {3, [5]uint8{0b001, 0b001, 0b010, 0b100, 0b100}},
	'%': {3, [5]uint8{0b101, 0b001, 0b010, 0b100, 0b101}},
	'°': {2, [5]uint8{0b11, 0b11, 0, 0, 0}},
	'=': {3, [5]uint8{0, 0b111, 0, 0b111, 0}},
	'(': {2, [5]uint8{0b01, 0b10, 0b10, 0b10, 0b01}},
	')': {2, [5]uint8{0b10, 0b01, 0b01, 0b01, 0b10}},
	'<': {3, [5]uint8{0b001, 0b010, 0b100, 0b010, 0b001}},
	'>': {3, [5]uint8{0b100, 0b010, 0b001, 0b010, 0b100}},
	'♥': {5, [5]uint8{0b01010, 0b11111, 0b11111, 0b01110, 0b00100}},
	'🔊': {3, [5]uint8{0b001, 0b111, 0b111, 0b111, 0b001}},
}

func renderStringColumns(s string) [][matrixRows]uint8 {
	var cols [][matrixRows]uint8
	runes := []rune(s)
	for i, ch := range runes {
		if ch != 'ß' {
			ch = unicode.ToUpper(ch)
		}
		g, ok := textFont[ch]
		if !ok {
			g = textFont[' ']
		}
		for dx := 0; dx < int(g.w); dx++ {
			var col [matrixRows]uint8
			shift := int(g.w) - 1 - dx
			for row := 0; row < matrixRows; row++ {
				if (g.r[row]>>shift)&1 != 0 {
					col[row] = 0xff
				}
			}
			cols = append(cols, col)
		}
		if i+1 < len(runes) {
			cols = append(cols, [matrixRows]uint8{})
		}
	}
	return cols
}
