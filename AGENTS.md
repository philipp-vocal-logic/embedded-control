# `embedded-control` — Lab Hardware Inventory & Routing Rules

> **Principle (DO NOT ASSUME, MEASURE FACTS — KISS & YAGNI)**: Never assume two boards in the same family share the same package, flash, or pinout, and never trust unverified prose over live silicon. Measure hardware facts (debug TAP/DPIDR, chip/package eFuses, flash JEDEC IDs, and GPIO state) directly using the standard embedded toolchain (`openocd`, `openocd-rpi`, `openocd-esp32`, `gdb-multiarch`, `arm-none-eabi-readelf`, `arm-none-eabi-nm`, `arm-none-eabi-objdump`, `riscv64-unknown-elf-readelf`, `riscv64-unknown-elf-nm`, `riscv64-unknown-elf-objdump`, `stty`, `ssh`). Never wrap them in custom Python CLIs, shims, or error-truncating shell layers, and keep each fact in one authoritative file so it cannot rot.

---

## 1. Self-Indexing Hardware Inventory (`boards/<variant>-<probe_serial>.toml`)

Every board manifest in [`boards/`](boards) is named `<variant>-<probe_serial>.toml`, where `<variant>` follows the schema `<family>_<variant_slug>` (e.g. `rp2040_pico`, `rp2350_pico2_w`, `esp32c6_fh4`, `esp32c6_qfn40`). Listing [`boards/`](boards) or globbing `boards/<family>_*.toml` immediately identifies every target's silicon `family`, physical package/module `variant`, and `probe_serial` without a separate routing table.

All per-board hardware facts (`host`, `family`, `variant`, `probe_serial`, `/dev/serial/by-id/...` `uart_device`, `recovery_uart_device`, `[[signals]]`, and `[[tasks]]`) live exclusively in [`boards/<variant>-<probe_serial>.toml`](boards) (single source of truth).

---

## 2. Target Workflow (On-Demand Context)

Before flashing, booting, debugging, or capturing UART output on any board:

1. **Discover and read [`boards/<variant>-<probe_serial>.toml`](boards)** for the authoritative `host`, `family`, `variant`, `probe_serial`, `uart_device`, `recovery_uart_device` (ESP32-C6), `[[signals]]`, and `[[tasks]]`.
2. **Read [`quirks/<family>.md`](quirks)** ([`quirks/rp2040.md`](quirks/rp2040.md), [`quirks/rp2350.md`](quirks/rp2350.md), [`quirks/esp32c6.md`](quirks/esp32c6.md)) for that family's measured silicon/variant IDs, memory map, reserved/unbonded pins, debugger quirks ([`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg), [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg)), and copy-pasteable `openocd`, `gdb-multiarch`, and `stty` recipes.
3. **Verify hardware facts after any board or doc change** by running `uv run pytest` (offline manifest/provenance checks) and `HW_LIVE=1 uv run pytest` (live OpenOCD silicon & flash ID verification across `lab-host-01` and `lab-host-02`).
