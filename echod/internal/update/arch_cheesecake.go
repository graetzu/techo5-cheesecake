//go:build dot && cannoli && cheesecake

package update

// archSuffix marks the Echo Dot with Clock's builds (-tags dot,cannoli,cheesecake), published on its
// own channel rather than cannoli's: its kernel module (cheesecake-hwfixup) and the drivers and
// firmware adopted from the unit's own backup are built from the same sources as cannoli's but are not
// interchangeable (different payload offsets, different FIT hash), so a release carrying only
// cannoli's assets offers this device nothing rather than the wrong thing (Manifest.Serves).
const archSuffix = "-cheesecake"

// rootfsArch is the key this device's root filesystem is published under: arm-cheesecake.
func rootfsArch() string { return arch }
