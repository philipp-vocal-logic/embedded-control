# `embedded-control`

Declarative hardware knowledge base, per-family silicon/debugger quirks (`quirks/*.md`), reusable OpenOCD Tcl configurations (`openocd/*.cfg`), and untracked timestamped board discovery cache (`boards/<variant>-<probe_serial>.toml`) for driving `openocd`, `gdb-multiarch`, `readelf`, `nm`, `objdump`, and `stty` directly against lab targets.

- **[`AGENTS.md`](AGENTS.md)**: On-demand routing rules, untracked `boards/<variant>-<probe_serial>.toml` cache schema (`measured_at`), and live discovery workflow.
- **`boards/<variant>-<probe_serial>.toml` (untracked local cache)**: Point-in-time measurement (`measured_at`) of per-board `host`, `family`, `variant`, `probe_serial`, and deterministic `/dev/serial/by-id/...` device paths.
- **[`quirks/`](quirks)**: Per-family memory maps, boot rules, reserved/unbonded pins, hard-wired PCB peripherals, silicon/debugger quirks, and direct toolchain recipes ([`quirks/rp2040.md`](quirks/rp2040.md), [`quirks/rp2350.md`](quirks/rp2350.md), [`quirks/esp32c6.md`](quirks/esp32c6.md)).
- **[`openocd/`](openocd)**: `$`-free Tcl configs safe for `-c "$(cat openocd/...)"` expansion over SSH and GDB pipes ([`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg), [`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg)).

## Validation

```bash
git config core.hooksPath .githooks  # once per clone
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
HW_LIVE=1 uv run pytest -q            # or -k <host> when a lab server is offline
```
