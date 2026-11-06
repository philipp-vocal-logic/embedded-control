# embedded-control (`hw`)

Minimal, fail-fast CLI governed by [`project-harness`](https://github.com/philipp-vocal-logic/project-harness) that unifies embedded hardware probe discovery, silicon capability extraction, register/memory debugging, offline board + ELF32 suitability checks, verified flash/SRAM loading, and AUTOSAR DLT v1 tracing/RPC over SSH (`lab-host-01` for RP2040/RP2350, `lab-host-02` for ESP32-C6).

## Usage

```bash
# 1. Discover connected USB debug probes over SSH
uv run hw discover --host lab-host-01
uv run hw discover --host lab-host-02

# 2. Extract hardware capability configuration from real silicon via OpenOCD
uv run hw extract --board boards/PROBE00000000002.toml --host lab-host-01 --output profiles/rp2040.toml
uv run hw extract --board boards/PROBE00000000001.toml --host lab-host-01 --output profiles/rp2350.toml
uv run hw extract --board boards/02:00:00:00:00:05.toml --host lab-host-02 --output profiles/esp32c6.toml

# 3. Read target registers (pc, sp, lr, status) and 32-bit memory words by address or ELF symbol
uv run hw debug --board boards/PROBE00000000001.toml --host lab-host-01 --read-address 0x40000000 --word-count 2
uv run hw debug --board boards/PROBE00000000001.toml --host lab-host-01 --image ../embedded-c89/build/rp2350/sram/firmware.elf --symbol tick_ms

# 4. Offline check: board wiring vs REAL_HARDWARE profile (+ optional ELF32 image vs memory)
uv run hw check --board boards/PROBE00000000002.toml
uv run hw check --board boards/PROBE00000000002.toml --image ../embedded-c89/build/rp2040/sram/firmware.elf --memory sram

# 5. Check, load, and verify ELF32 image in flash or SRAM over SSH/OpenOCD, then smoke-test tick_ms
uv run hw load  --board boards/PROBE00000000002.toml --image ../embedded-c89/build/rp2040/sram/firmware.elf --memory sram --host lab-host-01
uv run hw smoke --board boards/PROBE00000000002.toml --image ../embedded-c89/build/rp2040/sram/firmware.elf --host lab-host-01 --seconds 5

# 6. Read AUTOSAR DLT v1 trace packets or dispatch DLT RPC over SRAM or UART
uv run hw trace --board boards/PROBE00000000002.toml --image ../embedded-c89/build/rp2040/sram/firmware.elf --host lab-host-01
uv run hw rpc   --board boards/PROBE00000000002.toml --image ../embedded-c89/build/rp2040/sram/firmware.elf --host lab-host-01 --service switch-mode --args 1
uv run hw trace --transport uart --board boards/PROBE00000000002.toml --host lab-host-01 --baud 115200 --limit 4
```

### Exit Codes

- `0`: command succeeded (`check` and `load` pass with silent `stdout`).
- `1`: domain violation or rejection on `stdout` (`[ERR_CAPABILITY]`, `[ERR_IMAGE]`, or `[ERR_RPC]`).
- `2`: configuration, provenance, SSH/OpenOCD probe, verification, or protocol error on `stderr` (`[ERR_CONFIG]`, `[ERR_PROVENANCE]`, `[ERR_PROBE]`, `[ERR_VERIFY]`, or `[ERR_PROTOCOL]`).

## Development & Policy Checks

```bash
git config core.hooksPath .githooks
uv sync
uv run harness check
uv run pytest
HW_LIVE=1 uv run pytest tests/test_live.py
```
