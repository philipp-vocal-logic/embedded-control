# `esp32c6` — Target Specifications, Quirks, & Direct Toolchain Recipes

> **Board Manifests**: Look up `<probe_serial>`, `<uart_device>`, and `<recovery_uart_device>` in [`boards/02:00:00:00:00:05.toml`](../boards/02:00:00:00:00:05.toml), [`boards/02:00:00:00:00:02.toml`](../boards/02:00:00:00:00:02.toml), or [`boards/02:00:00:00:00:01.toml`](../boards/02:00:00:00:00:01.toml) (SSH host: `lab-host-02`).

---

## 1. Target Specifications & Memory Map

| Property | Specification |
| :--- | :--- |
| **Core / Architecture** | `riscv32` (`rv32imac_zicsr`, `EM_RISCV = 243`) |
| **Flash Region** | — (SRAM execution used for bare-metal targets) |
| **SRAM Region & Boot Rule** | `0x40800000`–`0x4086e610` (`440 KiB` usable HP SRAM; **`0x4086e610`–`0x4087ffff` is reserved by the ROM bootloader**). Entry point `esp32c6_entry` at `0x40800000`. |
| **GPIO Pins** | `0..30` (31 pins) |
| **Remote OpenOCD Command (`lab-host-02`)** | `openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg` + [`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg) |

---

## 2. Critical Silicon & Debugger Quirks

1. **ESP32-C6 OpenOCD `a0` Clobber ([`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg))**:
   - `openocd-esp32`'s `examine()` probes unsupported `vlenb`/`mtopi` CSRs, triggering a Debug Mode exception in the ESP32-C6 Debug ROM (`0x20000000`) that overwrites `a0` (`x10`) with `0x20000000` and briefly resumes the hart unless `examine-start`/`examine-end` hooks save and restore `a0`.
   - Always include [`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg) (or its inline `-event examine-start` / `examine-end` hooks) when attaching to a running ESP32-C6 target.
2. **ROM Bootloader SRAM Ceiling (`0x4086e610`)**:
   - Never link sections or place stack above `0x4086e610`; `0x4086e610`–`0x4087ffff` is used by the ESP32-C6 ROM bootloader.
3. **GDB Pipe Ordering, `gdb_memory_map disable`, & `monitor resume` on Detach**:
   - When connecting `gdb-multiarch` to `openocd-esp32` via `target extended-remote | ssh ...`, pass `-c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null'` as the **first** `-c` flag so Tcl output doesn't corrupt the GDB RSP pipe.
   - Always run `-ex "monitor resume"` before `-ex "detach"` so the target continues executing after GDB disconnects.
4. **Out-of-Band `EN` Recovery via Paired CP2102N (`recovery_uart_device`)**:
   - If the built-in USB-JTAG (`303a:1001`) disappears because firmware wedged the core or reconfigured USB pins, pulse `EN` via RTS on the board's paired `recovery_uart_device` from [`boards/<serial>.toml`](../boards). Never hardcode another board's CP2102N serial.

---

## 3. Direct Standard-Tool Recipes

Replace `<probe_serial>`, `<uart_device>`, and `<recovery_uart_device>` with the exact values from [`boards/<serial>.toml`](../boards) (e.g. `02:00:00:00:00:05`, `02:00:00:00:00:02`, or `02:00:00:00:00:01`).

### A. Inspect ELF Segments, Symbols, & Disassembly Locally
```bash
riscv32-esp-elf-readelf -h -l build/esp32c6/sram/firmware.elf
riscv32-esp-elf-nm -n build/esp32c6/sram/firmware.elf
riscv32-esp-elf-objdump -d -S build/esp32c6/sram/firmware.elf
```

### B. Load & Boot in SRAM via OpenOCD
```bash
ssh lab-host-02 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd-esp32 -c "adapter serial <probe_serial>" -f board/esp32c6-builtin.cfg -c "init; reset halt; load_image $d/image.elf; verify_image $d/image.elf; reg pc 0x40800000; resume; shutdown"' < build/esp32c6/sram/firmware.elf
```

### C. Source- & Struct-Aware Debugging via `gdb-multiarch` (with `a0` Preservation)
```bash
gdb-multiarch -q -batch build/esp32c6/sram/firmware.elf \
  -ex "target extended-remote | ssh lab-host-02 \"openocd-esp32 -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c 'esp32c6 configure -event examine-start { irscan esp32c6.tap0 0x11; foreach v {0x4000000006 0x4200000006 0x5c0088402a 0x1000000001} { drscan esp32c6.tap0 41 \\\$v; runtest 100 }; set r 0x[drscan esp32c6.tap0 41 0]; set ::_a0 [expr {(\\\$r >> 2) & 0xffffffff}] }' -c 'esp32c6 configure -event examine-end { riscv dmi_write 0x04 \\\$::_a0; riscv dmi_write 0x17 0x23100a }'\"" \
  -ex "info reg pc sp a0" \
  -ex "p tick_ms" \
  -ex "p trace_ringbuffer" \
  -ex "monitor resume" \
  -ex "detach"
```

### D. UART Stream Capture & Out-of-Band Reset Recovery
```bash
# Read raw bytes from the board's deterministic /dev/serial/by-id/ UART path:
ssh lab-host-02 'DEV="<uart_device>"; stty -F "$DEV" 115200 raw -echo && timeout 1.0 head -c 128 "$DEV" | xxd'

# Recover an ESP32-C6 board whose USB-JTAG (303a:1001) disappeared by pulsing EN via its paired CP2102N recovery_uart_device:
ssh lab-host-02 'python3 -c "import fcntl, termios, time; fd = open(\"<recovery_uart_device>\", \"rb\"); fcntl.ioctl(fd, termios.TIOCMBIS, int.to_bytes(termios.TIOCM_RTS, 4, \"little\")); time.sleep(0.1); fcntl.ioctl(fd, termios.TIOCMBIC, int.to_bytes(termios.TIOCM_RTS, 4, \"little\"))"'
```
