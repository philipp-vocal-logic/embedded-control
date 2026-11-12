# `esp32c6` — Target Specifications, Quirks, & Direct Toolchain Recipes

> **Board Discovery Cache**: Look up cached `<host>`, `<probe_serial>`, `<uart_device>`, `<recovery_uart_device>`, `variant`, and `measured_at` in untracked `boards/esp32c6_*.toml`, and verify against live silicon (`# recipe: measure`) before assuming topology is unchanged. See [`SETUP.md`](../SETUP.md) for `openocd-esp32` provisioning.

---

## 1. Target Specification

```toml
[family]
name = "esp32c6"
arch = "riscv32"
elf_machine = 243
transport = "jtag"
debug_id = "0x0000dc25"
silicon_id = "0x02206110"
breakpoints = 4
watchpoints = 4
openocd_bin = "openocd-esp32"
openocd_version = "Open On-Chip Debugger v0.12.0-esp32-20260831"
quirks_cfg = "openocd/esp32c6-quirks.cfg"
gdb_cmd_style = "subcommand"
readelf_bin = "riscv64-unknown-elf-readelf"

[memory]
flash_base = 0x42000000
flash_boot_rule = "ESP image magic 0xe9 (chip_id=13) at flash offset 0x0 (direct/merged) or bootloader+partition+app; mapped into 0x42000000 MMU window"
sram_base = 0x40800000
sram_end = 0x4086e610
sram_reserved_end = 0x40880000
gpio_pads_base = 0x60090000
gpio_io_base = 0x60091000
gpio_count = 31

[variants.esp32c6_fh4]
flash_bytes = 0x400000
reserved_pins = [10, 11, 12, 13, 24, 25, 26, 27, 28, 29, 30]
pcb_peripherals = "ESP32-C6FH4 QFN32 (4 MiB in-package XMC SiP flash; GPIO10,11 unbonded, GPIO14 bonded): BOOT on GPIO9 (active-low); status indicator on GPIO8 (WS2812 or discrete LED)"
live_tokens = ["0x0000dc25", "19080000 00000029", "02206110"]
flash_rdids = ["RDID=0x164046"]

[variants.esp32c6_qfn40]
flash_bytes = 0x800000
reserved_pins = [12, 13, 14, 24, 25, 26, 27, 28, 29, 30]
pcb_peripherals = "ESP32-C6 QFN40 (8 MiB external SPI flash; GPIO14 unbonded, GPIO10,11 bonded): BOOT on GPIO9 (active-low); status indicator on GPIO8 (WS2812 or discrete LED)"
live_tokens = ["0x0000dc25", "18080000 00000000", "02206110"]
flash_rdids = ["RDID=0x1740c8", "RDID=0x174020"]
```

---

## 2. Critical Silicon & Debugger Quirks

1. **Package Bonding Split (`esp32c6_fh4` QFN32 vs. `esp32c6_qfn40` QFN40)**:
   - **Symptom**: Driving `GPIO10`/`11` on `esp32c6_fh4` or `GPIO14` on `esp32c6_qfn40` produces no external signal despite register writes succeeding.
   - **Root Cause**: Both share USB-JTAG on `GPIO12`–`13` and SPI0/1 flash on `GPIO24`–`30`, but `QFN32` (`PKG_VERSION=1`, `0x600b0850 = 0x19080000`) leaves `GPIO10`–`11` unbonded, whereas `QFN40` (`PKG_VERSION=0`, `0x600b0850 = 0x18080000`) leaves `GPIO14` unbonded.
   - **Guard**: Verify `variant` via `measure_esp32c6` (`# recipe: measure`) before assigning pins.
2. **OpenOCD `a0` Clobber, Halted `init` State, & Non-Resetting `gdb-attach` ([`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg))**:
   - **Symptom**: Connecting OpenOCD or GDB overwrites `a0` (`x10`) with `0x20000000` or resets live SRAM firmware back to `PC=0x40000000, SP=0`.
   - **Root Cause**: `openocd-esp32` (`v0.12.0-esp32-20260831`) probes unsupported `vlenb`/`mtopi` CSRs during `examine()`, trapping into ESP32-C6 Debug ROM (`0x20000000`) and clobbering `a0`; meanwhile `esp_common.cfg`'s default `gdb-attach` runs `reset halt` whenever PMP memory protection is active.
   - **Guard**: Always load [`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg), which polls `dmstatus.allhalted` in `examine-start` (note: `init` leaves the hart halted, so one-shot commands must `resume` before `shutdown`), saves/restores `a0` across `examine-end`, and overrides `gdb-attach` to halt in-place. Note that in JimTcl, unbraced `expr ((0x[drscan ...]>>2)&0xffffffff)` must contain **no spaces** (JimTcl `expr` accepts a single argument).
3. **ROM Bootloader SRAM Ceiling (`0x4086e610`) & Explicit SRAM Entry**:
   - **Symptom**: Stack corruption or boot failure when linking near top of HP SRAM, or trap on `sram_boot_esp32c6` when `.vectors` precedes `_start`.
   - **Root Cause**: `0x4086e610`–`0x4087ffff` is reserved by the ROM bootloader, and `load_image` does not set `PC` from ELF `e_entry` (`sram_boot_esp32c6` defaults `entry_addr` to `0x40800000`).
   - **Guard**: Keep SRAM sections/stack below `0x4086e610`, and pass ELF `e_entry` (from `readelf -h`) as the 2nd argument to `sram_boot_esp32c6` whenever `_start != 0x40800000`.
4. **GDB Pipe Subcommand Syntax (`gdb port`) & `monitor resume`**:
   - **Symptom**: Deprecation noise on `stdout` or RSP packet corruption during GDB pipe attach.
   - **Root Cause**: Unlike stock `openocd 0.12.0`, `openocd-esp32` deprecates `gdb_port`/`gdb_memory_map` in favor of subcommands (`gdb port`, `gdb memory_map`).
   - **Guard**: Pass `-ex "set remotetimeout 10"`, `-ex "set arch riscv:rv32"`, `-c 'gdb port pipe; gdb memory_map disable; log_output /dev/null'` **first**, and `-ex "monitor resume"` before `-ex "detach"` (`# recipe: gdb-probe`).
5. **Out-of-Band `EN` Reset on Dual-Transistor DevKits (`# recipe: recover-reset`)**:
   - **Symptom**: Built-in USB-JTAG (`303a:1001`) vanishes after firmware wedges the core or reconfigures `GPIO12`–`13`, or pulsing `RTS` alone fails to reset the chip.
   - **Root Cause**: Linux tty `open()` asserts both `DTR=1` and `RTS=1`; on Espressif's cross-coupled dual-NPN `DTR`/`RTS` auto-download circuit, `DTR=1, RTS=1` keeps both transistors **off** (`EN=1, GPIO9=1`). Asserting `EN=0` requires `DTR=0, RTS=1`.
   - **Guard**: Clear `TIOCM_DTR` via `TIOCMBIC` before pulsing `TIOCM_RTS` on `recovery_uart_device` under `flock` (`# recipe: recover-reset`).

---

## 3. Direct Standard-Tool Recipes

Substitute `<host>`, `<probe_serial>`, `<uart_device>`, and `<recovery_uart_device>` from `boards/esp32c6_*.toml`, and `<repo>` with the path to this `embedded-control` checkout.

### A. Inspect ELF Segments, Symbols, & Disassembly Locally
```bash
# recipe: inspect-elf
riscv64-unknown-elf-readelf -h -l build/esp32c6/sram/firmware.elf
riscv64-unknown-elf-nm -n build/esp32c6/sram/firmware.elf
riscv64-unknown-elf-objdump -d -S build/esp32c6/sram/firmware.elf
```

### B. Program Flash (`program_esp`)
```bash
# recipe: flash
# Adjust offset 0x0 (merged/direct-boot image) to 0x10000 when flashing a standalone app partition:
ssh <host> "d=\$(mktemp -d) && trap 'rm -rf \"\$d\"' EXIT && cd \"\$d\" && cat > image.bin && flock -w 10 '/tmp/probe-<probe_serial>.lock' openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat <repo>/openocd/esp32c6-quirks.cfg)' -c 'program_esp image.bin 0x0 verify reset exit'" < build/esp32c6/flash/firmware.bin
```

### C. Load & Boot in SRAM via OpenOCD ([`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg))
```bash
# recipe: sram-boot
# Pass the ELF Entry point address (from readelf -h) as the 2nd arg if _start is not at 0x40800000:
ssh <host> "d=\$(mktemp -d) && trap 'rm -rf \"\$d\"' EXIT && cd \"\$d\" && cat > image.elf && flock -w 10 '/tmp/probe-<probe_serial>.lock' openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat <repo>/openocd/esp32c6-quirks.cfg)' -c 'init; sram_boot_esp32c6 image.elf; shutdown'" < build/esp32c6/sram/firmware.elf
```

### D. Source- & Struct-Aware Debugging via `gdb-multiarch`
```bash
# recipe: gdb-probe
# Pass build/esp32c6/sram/firmware.elf before -ex flags when inspecting DWARF symbols/structs:
gdb-multiarch -q -batch \
  -ex "set remotetimeout 10" \
  -ex "set arch riscv:rv32" \
  -ex "target extended-remote | ssh <host> \"flock -w 10 '/tmp/probe-<probe_serial>.lock' openocd-esp32 -c 'gdb port pipe; gdb memory_map disable; log_output /dev/null' -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat <repo>/openocd/esp32c6-quirks.cfg)'\"" \
  -ex "info reg pc sp a0" \
  -ex "monitor resume" \
  -ex "detach"
```

### E. UART Stream Capture (`stty` / `xxd`)
```bash
# recipe: uart-capture
# Single open fd under flock with -hupcl prevents concurrent reads and DTR/RTS toggles on close:
ssh <host> "flock -w 10 '/tmp/probe-<probe_serial>.lock' sh -c '(stty 115200 raw -echo -hupcl && timeout 1.0 head -c 128) < \"<uart_device>\"' | xxd"
```

### F. Out-of-Band `EN` Reset Recovery (`recovery_uart_device`)
```bash
# recipe: recover-reset
# Clear DTR before pulsing RTS so Espressif's dual-NPN auto-download circuit asserts EN=0 cleanly:
ssh <host> "flock -w 10 '/tmp/probe-<probe_serial>.lock' python3 -c 'import fcntl, os, termios, time; fd = os.open(\"<recovery_uart_device>\", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); dtr = int.to_bytes(termios.TIOCM_DTR, 4, \"little\"); rts = int.to_bytes(termios.TIOCM_RTS, 4, \"little\"); fcntl.ioctl(fd, termios.TIOCMBIC, dtr); fcntl.ioctl(fd, termios.TIOCMBIS, rts); time.sleep(0.1); fcntl.ioctl(fd, termios.TIOCMBIC, rts); os.close(fd)'"
```

### G. Measure Silicon, eFuse Package, & SPI1 Flash JEDEC IDs (`measure_esp32c6`)
```bash
# recipe: measure
ssh <host> "flock -w 10 '/tmp/probe-<probe_serial>.lock' openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat <repo>/openocd/esp32c6-quirks.cfg)' -c 'init; measure_esp32c6; shutdown'"
```
