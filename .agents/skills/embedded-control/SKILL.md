---
name: embedded-control
description: >-
  Declarative lab hardware knowledge base (RP2040, RP2350, ESP32-C6), untracked timestamped
  boards/<variant>-<probe_serial>.toml discovery cache, per-family silicon/debugger quirks, and
  direct recipes for openocd, gdb-multiarch, readelf, nm, objdump, and stty. Activate whenever
  inspecting, flashing, loading, or debugging embedded targets.
---

# `embedded-control` Hardware Knowledge Base Skill

> **DO NOT ASSUME, MEASURE FACTS**: **Live silicon is the only source of truth.** Never assume boards in the same family share the same package, flash, or bonded pins, and never treat cached config files as permanent truth. Measure silicon/eFuse/flash IDs and GPIO state directly on hardware.

When working with lab hardware:

1. **Read [`quirks/<family>.md`](../../../quirks)** ([`rp2040.md`](../../../quirks/rp2040.md), [`rp2350.md`](../../../quirks/rp2350.md), or [`esp32c6.md`](../../../quirks/esp32c6.md)) for only the active target family's measured silicon/variant IDs, memory map, reserved/unbonded pins, hard-wired PCB peripherals, and direct `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` recipes.
2. **Inspect or refresh untracked `boards/<variant>-<probe_serial>.toml` (where `<variant>` starts with `<family>_`)** for the target board's cached `measured_at` timestamp, `host` (discoverable from `~/.ssh/config` on cold start), `family`, `variant`, `probe_serial`, deterministic `/dev/serial/by-id/...` `uart_device`, and `recovery_uart_device` (ESP32-C6). Always verify cached topology against live hardware over SSH (`HW_LIVE=1 uv run pytest` or the OpenOCD measurement recipes in [`quirks/<family>.md`](../../../quirks)) and update `measured_at` (`date -u +"%Y-%m-%dT%H:%M:%SZ"`) when refreshing.
3. **Pass [`openocd/esp32c6-quirks.cfg`](../../../openocd/esp32c6-quirks.cfg) and [`openocd/cortex-m-sram.cfg`](../../../openocd/cortex-m-sram.cfg)** (resolved relative to this repository root when working inside external firmware directories) into remote OpenOCD over SSH via `-c "$(cat <repo>/openocd/...)"` (both configs use `[set ...]` instead of `$` variables so they expand cleanly without multi-level shell escaping).
