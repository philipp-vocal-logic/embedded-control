# `embedded-control`

Declarative hardware knowledge base, self-indexing board wiring inventory (`boards/<variant>-<probe_serial>.toml`), per-family silicon/debugger quirks (`quirks/*.md`), and reusable OpenOCD Tcl configurations (`openocd/*.cfg`) for driving `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` directly against the lab targets on `lab-host-01` (RP2040, RP2350) and `lab-host-02` (ESP32-C6).

- **[`AGENTS.md`](AGENTS.md)**: On-demand routing rules and target workflow.
- **[`boards/`](boards)** (`boards/<variant>-<probe_serial>.toml`): Self-indexing single source of truth for per-board `host`, `family`, `variant`, `probe_serial`, deterministic `/dev/serial/by-id/...` device paths, `[[signals]]`, and `[[tasks]]`.
- **[`quirks/`](quirks)**: Per-family memory maps, boot rules, silicon/debugger quirks, and direct toolchain recipes:
  - [`quirks/rp2040.md`](quirks/rp2040.md)
  - [`quirks/rp2350.md`](quirks/rp2350.md)
  - [`quirks/esp32c6.md`](quirks/esp32c6.md)
- **[`openocd/`](openocd)** (`$`-free Tcl configs safe for `-c "$(cat openocd/...)"` expansion over SSH and GDB pipes):
  - [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg): Preserves `a0` across `openocd-esp32`'s `examine()` CSR probe exception and provides `sram_boot_esp32c6`.
  - [`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg): Provides `sram_boot_cortex_m` to disable the watchdog and boot an SRAM ELF image by reading `[SP, Reset_Handler]` directly from target SRAM.

## Required System Packages & Verified Toolchain Provenance

One transparent standard toolchain is used across the lab—no shims or fallback wrappers:

- **Workstation / Agent (`apt`)**:
  ```bash
  sudo apt-get update && sudo apt-get install -y gdb-multiarch binutils-arm-none-eabi gcc-arm-none-eabi binutils-riscv64-unknown-elf gcc-riscv64-unknown-elf xxd openssh-client
  ```
- **`lab-host-01` (`rp2040`, `rp2350`)**:
  - `apt`: `openocd libhidapi-hidraw0 libusb-1.0-0 libudev1 coreutils`
  - Verified probe binaries: `openocd` (`Open On-Chip Debugger 0.12.0`) and `/usr/local/bin/openocd-rpi` (`Open On-Chip Debugger 0.12.0+dev-gcf9c0b4`, see [`quirks/rp2350.md`](quirks/rp2350.md)).
- **`lab-host-02` (`esp32c6`)**:
  - `apt`: `libusb-1.0-0 libudev1 coreutils python3`
  - Verified probe binary: `/usr/local/bin/openocd-esp32` (`Open On-Chip Debugger v0.12.0-esp32-20260831`, see [`quirks/esp32c6.md`](quirks/esp32c6.md)).

## Validation

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
HW_LIVE=1 uv run pytest -q
```
