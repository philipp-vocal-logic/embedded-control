# `embedded-control` — Lab Hardware Inventory & Routing Rules

> **Principle (KISS & YAGNI)**: Drive the standard embedded toolchain (`openocd`, `openocd-rpi`, `openocd-esp32`, `gdb-multiarch`, `arm-none-eabi-readelf`, `arm-none-eabi-nm`, `arm-none-eabi-objdump`, `riscv32-esp-elf-readelf`, `stty`, `ssh`) directly. Never wrap them in custom Python CLIs or error-truncating shell layers.

---

## 1. Lab Hardware Inventory (`boards/*.toml`)

| Board Manifest | SSH Host | Family | Variant | Family Quirks & Recipes | `LED_STATUS` | `LED_USER` | `BUTTON_USER` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [`boards/PROBE00000000002.toml`](boards/PROBE00000000002.toml) | `lab-host-01` | `rp2040` | `pico` | [`quirks/rp2040.md`](quirks/rp2040.md) | GPIO 25 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) |
| [`boards/PROBE00000000001.toml`](boards/PROBE00000000001.toml) | `lab-host-01` | `rp2350` | `pico2_w` | [`quirks/rp2350.md`](quirks/rp2350.md) | GPIO 16 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) |
| [`boards/PROBE00000000003.toml`](boards/PROBE00000000003.toml) | `lab-host-01` | `rp2350` | `pico2_w` | [`quirks/rp2350.md`](quirks/rp2350.md) | GPIO 16 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) |
| [`boards/02:00:00:00:00:05.toml`](boards/02:00:00:00:00:05.toml) | `lab-host-02` | `esp32c6` | — | [`quirks/esp32c6.md`](quirks/esp32c6.md) | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) |
| [`boards/02:00:00:00:00:02.toml`](boards/02:00:00:00:00:02.toml) | `lab-host-02` | `esp32c6` | — | [`quirks/esp32c6.md`](quirks/esp32c6.md) | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) |
| [`boards/02:00:00:00:00:01.toml`](boards/02:00:00:00:00:01.toml) | `lab-host-02` | `esp32c6` | — | [`quirks/esp32c6.md`](quirks/esp32c6.md) | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) |

---

## 2. Target Workflow (On-Demand Context)

Before flashing, booting, debugging, or capturing UART output on any board:

1. **Read the board manifest (`boards/<serial>.toml`)** to get the exact `host`, `probe_serial`, `uart_device`, `recovery_uart_device` (ESP32-C6), and `[[signals]]` / `[[tasks]]` definitions.
2. **Read the family quirks file (`quirks/<family>.md`)** for that target's memory map, boot rules, silicon/debugger quirks ([`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg), [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg)), and copy-pasteable `openocd`, `gdb-multiarch`, and `stty` recipes:
   - [`quirks/rp2040.md`](quirks/rp2040.md) — Cortex-M0+, `boot2` CRC32, SRAM `VTOR`/`SP`/`PC` + watchdog `0x4005b000`, `gdb_memory_map disable`.
   - [`quirks/rp2350.md`](quirks/rp2350.md) — Cortex-M33, `openocd-rpi`, PICOBIN `IMAGE_DEF`, SRAM `VTOR`/`SP`/`PC` + watchdog `0x400db000`, `gdb_memory_map disable`.
   - [`quirks/esp32c6.md`](quirks/esp32c6.md) — RISC-V (`rv32imac_zicsr`), `openocd-esp32`, `0x4086e610` ROM bootloader SRAM ceiling, `a0` CSR probe preservation, CP2102N `EN`/RTS recovery.
