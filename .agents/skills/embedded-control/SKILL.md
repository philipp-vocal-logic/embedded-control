---
name: embedded-control
description: >-
  Declarative lab hardware inventory (RP2040, RP2350, ESP32-C6 on lab-host-01 and lab-host-02),
  deterministic /dev/serial/by-id UART mappings, per-family silicon/debugger quirks, and direct
  recipes for openocd, gdb-multiarch, readelf, nm, objdump, and stty. Activate whenever inspecting,
  flashing, loading, or debugging embedded targets.
---

# `embedded-control` Hardware Knowledge Base Skill

> **DO NOT ASSUME, MEASURE FACTS**: Never assume boards in the same family share the same package, flash, or bonded pins. Measure silicon/eFuse/flash IDs and GPIO state directly on hardware, and keep each fact in one authoritative file so it cannot rot.

When working with lab hardware on `lab-host-01` (RP2040 / RP2350) or `lab-host-02` (ESP32-C6):

1. **Discover and read [`boards/<variant>-<probe_serial>.toml`](../../../boards)** (single source of truth, where `<variant>` starts with `<family>_`) for the target board's authoritative `host`, `family`, `variant`, `probe_serial`, deterministic `/dev/serial/by-id/...` `uart_device`, `recovery_uart_device` (ESP32-C6), and `[[signals]]` / `[[tasks]]`.
2. **Read [`quirks/<family>.md`](../../../quirks)** ([`rp2040.md`](../../../quirks/rp2040.md), [`rp2350.md`](../../../quirks/rp2350.md), or [`esp32c6.md`](../../../quirks/esp32c6.md)) for only the active target family's measured silicon/variant IDs, memory map, reserved/unbonded pins, and direct `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` recipes.
3. **Pass [`openocd/esp32c6-quirks.cfg`](../../../openocd/esp32c6-quirks.cfg) and [`openocd/cortex-m-sram.cfg`](../../../openocd/cortex-m-sram.cfg)** into remote OpenOCD over SSH via `-c "$(cat openocd/...)"` (both configs use `[set ...]` instead of `$` variables so they expand cleanly without multi-level shell escaping).
