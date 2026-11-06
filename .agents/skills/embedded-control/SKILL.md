---
name: embedded-control
description: >-
  Declarative lab hardware inventory (RP2040, RP2350, ESP32-C6 on lab-host-01 and lab-host-02),
  deterministic /dev/serial/by-id UART mappings, silicon/debugger quirks, and direct recipes
  for openocd, gdb-multiarch, readelf, nm, objdump, and stty. Activate whenever inspecting,
  flashing, loading, or debugging embedded targets.
---

# `embedded-control` Hardware Knowledge Base Skill

When working with lab hardware on `lab-host-01` (RP2040 / RP2350) or `lab-host-02` (ESP32-C6):

1. **Read [`AGENTS.md`](../../../AGENTS.md)** in the `embedded-control` repository for:
   - The complete board inventory table (`probe_serial`, SSH `host`, GPIO wiring, deterministic `/dev/serial/by-id/...` `uart_device`, and ESP32-C6 `recovery_uart_device`).
   - Target memory maps and boot requirements (RP2040 256B `boot2` CRC32, RP2350 `IMAGE_DEF`, Cortex-M SRAM `VTOR`/`SP`/`PC` + watchdog clear, and the ESP32-C6 `0x4086e610` ROM bootloader SRAM ceiling).
   - Copy-pasteable recipes for `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty`.
2. **Use [`boards/*.toml`](../../../boards)** as the authoritative per-board wiring and connection manifests.
3. **Use [`openocd/esp32c6-quirks.cfg`](../../../openocd/esp32c6-quirks.cfg) and [`openocd/cortex-m-sram.cfg`](../../../openocd/cortex-m-sram.cfg)** when invoking OpenOCD directly.
