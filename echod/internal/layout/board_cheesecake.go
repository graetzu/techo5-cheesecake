//go:build dot && cannoli && cheesecake

package layout

const boardCheesecake = "cheesecake"

// buildBoard is the Echo Dot with Clock (5th gen, AEOCZ, Fire OS's ro.product.device "cheesecake")
// whatever the unit says: its build runs on nothing else. It is built on the Echo Dot 5th gen's
// (-tags dot,cannoli,cheesecake), the same way the Echo Dot 4th gen's is (board_brownie.go): the same
// MT8519, the same MediaTek audio front end (eTDM1 microphones and eTDM2 speaker at 96 kHz, UL9 and
// DL2) and the same Wi-Fi and Bluetooth chip (MT7663), confirmed on one unit, 2026-12-17 (same I2C
// amplifier and microphone converter addresses as cannoli's, same module and firmware file names).
// Where the two differ, a file of its own says so; none has been needed yet but this one and
// arch_cheesecake.go. The 5x21 clock display (and timer/alarm indicators) is driven by
// internal/feature/clockmatrix via /sys/class/leds/*:frame_{0,1,2}.
func buildBoard() (board, model, name string) {
	return boardCheesecake, "Echo Dot with Clock 5 (cheesecake)", "Echo Dot"
}

// Cannoli is whether this build is the Echo Dot 5th gen's family, which the Echo Dot with Clock's is.
func Cannoli() bool { return true }

// Brownie is whether this is the Echo Dot 4th gen: never on this one.
func Brownie() bool { return false }

// Churro is whether this is the Echo Pop 1st gen: never on this one.
func Churro() bool { return false }
