# `embedded-control` — Lab Hardware Inventory & Routing Rules

> **Principle (DO NOT ASSUME, MEASURE FACTS — KISS & YAGNI)**: Never assume two boards in the same family share the same package, flash, or pinout, and never trust unverified prose over live silicon. Measure hardware facts (debug TAP/DPIDR, chip/package eFuses, flash JEDEC IDs, and GPIO state) directly using the standard embedded toolchain (`openocd`, `openocd-rpi`, `openocd-esp32`, `gdb-multiarch`, `arm-none-eabi-readelf`, `arm-none-eabi-nm`, `arm-none-eabi-objdump`, `riscv64-unknown-elf-readelf`, `riscv64-unknown-elf-nm`, `riscv64-unknown-elf-objdump`, `stty`, `ssh`). Never wrap them in custom Python CLIs, shims, or error-truncating shell layers, and keep each fact in one authoritative file so it cannot rot.

---

## 1. Lab Hardware Routing Index (`boards/*.toml`)

Every board `variant` follows the schema `<family>_<variant_slug>` so both the silicon family and the physical module/package variant are obvious at a glance. Per-board signal wiring (`[[signals]]`), task schedules (`[[tasks]]`), and `/dev/serial/by-id/...` device paths live exclusively in [`boards/<serial>.toml`](boards) (single source of truth).

| Board Manifest | SSH Host | Family | Variant | Family Quirks & Recipes |
| :--- | :--- | :--- | :--- | :--- |
| [`boards/PROBE00000000002.toml`](boards/PROBE00000000002.toml) | `lab-host-01` | `rp2040` | `rp2040_pico` | [`quirks/rp2040.md`](quirks/rp2040.md) |
| [`boards/PROBE00000000001.toml`](boards/PROBE00000000001.toml) | `lab-host-01` | `rp2350` | `rp2350_pico2_w` | [`quirks/rp2350.md`](quirks/rp2350.md) |
| [`boards/PROBE00000000003.toml`](boards/PROBE00000000003.toml) | `lab-host-01` | `rp2350` | `rp2350_pico2_w` | [`quirks/rp2350.md`](quirks/rp2350.md) |
| [`boards/02:00:00:00:00:05.toml`](boards/02:00:00:00:00:05.toml) | `lab-host-02` | `esp32c6` | `esp32c6_fh4` | [`quirks/esp32c6.md`](quirks/esp32c6.md) |
| [`boards/02:00:00:00:00:02.toml`](boards/02:00:00:00:00:02.toml) | `lab-host-02` | `esp32c6` | `esp32c6_qfn40` | [`quirks/esp32c6.md`](quirks/esp32c6.md) |
| [`boards/02:00:00:00:00:01.toml`](boards/02:00:00:00:00:01.toml) | `lab-host-02` | `esp32c6` | `esp32c6_qfn40` | [`quirks/esp32c6.md`](quirks/esp32c6.md) |

---

## 2. Target Workflow (On-Demand Context)

Before flashing, booting, debugging, or capturing UART output on any board:

1. **Read [`boards/<serial>.toml`](boards)** for the authoritative `host`, `family`, `variant`, `probe_serial`, `uart_device`, `recovery_uart_device` (ESP32-C6), `[[signals]]`, and `[[tasks]]`.
2. **Read [`quirks/<family>.md`](quirks)** for that family's measured silicon/variant IDs, memory map, reserved/unbonded pins, debugger quirks ([`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg), [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg)), and copy-pasteable `openocd`, `gdb-multiarch`, and `stty` recipes.
3. **Verify hardware facts after any board or doc change** by running `uv run pytest` (offline manifest/table/provenance checks) and `HW_LIVE=1 uv run pytest` (live OpenOCD silicon & flash ID verification across `lab-host-01` and `lab-host-02`).
