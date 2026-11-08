# `embedded-control`

Declarative hardware knowledge base, self-indexing board inventory (`boards/<variant>-<probe_serial>.toml`), per-family silicon/debugger quirks (`quirks/*.md`), and reusable OpenOCD Tcl configurations (`openocd/*.cfg`) for driving `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` directly against lab targets.

- **[`AGENTS.md`](AGENTS.md)**: On-demand routing rules and target workflow.
- **[`boards/`](boards)** (`boards/<variant>-<probe_serial>.toml`): Single source of truth for per-board `host`, `family`, `variant`, `probe_serial`, deterministic `/dev/serial/by-id/...` device paths, and `[[signals]]`.
- **[`quirks/`](quirks)**: Per-family memory maps, boot rules, silicon/debugger quirks, and direct toolchain recipes ([`quirks/rp2040.md`](quirks/rp2040.md), [`quirks/rp2350.md`](quirks/rp2350.md), [`quirks/esp32c6.md`](quirks/esp32c6.md)).
- **[`openocd/`](openocd)**: `$`-free Tcl configs safe for `-c "$(cat openocd/...)"` expansion over SSH and GDB pipes ([`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg), [`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg)).

## Validation

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
HW_LIVE=1 uv run pytest -q
```
