# `embedded-control`

Declarative hardware knowledge base, board wiring inventory (`boards/*.toml`), per-family silicon/debugger quirks (`quirks/*.md`), and reusable OpenOCD Tcl configurations (`openocd/*.cfg`) for driving `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` directly against the lab targets on `lab-host-01` (RP2040, RP2350) and `lab-host-02` (ESP32-C6).

- **[`AGENTS.md`](AGENTS.md)**: Lean lab inventory table and on-demand routing rules.
- **[`boards/`](boards)**: Per-board wiring (`[[signals]]`, `[[tasks]]`), SSH host, and deterministic `/dev/serial/by-id/...` device paths.
- **[`quirks/`](quirks)**: Per-family memory maps, boot rules, silicon/debugger quirks, and direct toolchain recipes:
  - [`quirks/rp2040.md`](quirks/rp2040.md)
  - [`quirks/rp2350.md`](quirks/rp2350.md)
  - [`quirks/esp32c6.md`](quirks/esp32c6.md)
- **[`openocd/`](openocd)** (`$`-free Tcl configs safe for `-c "$(cat openocd/...)"` expansion over SSH and GDB pipes):
  - [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg): Preserves `a0` across `openocd-esp32`'s `examine()` CSR probe exception and provides `sram_boot_esp32c6`.
  - [`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg): Provides `sram_boot_cortex_m` to disable the watchdog and boot an SRAM ELF image by reading `[SP, Reset_Handler]` directly from target SRAM.

## Validation

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
HW_LIVE=1 uv run pytest -q
```
