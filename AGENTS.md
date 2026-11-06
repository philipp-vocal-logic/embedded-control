# `embedded-control` — Lab Hardware Inventory & Direct Toolchain Recipes

> **Principle (KISS & YAGNI)**: Drive the standard embedded toolchain (`openocd`, `gdb-multiarch`, `arm-none-eabi-readelf`, `arm-none-eabi-nm`, `arm-none-eabi-objdump`, `riscv32-esp-elf-readelf`, `stty`, `ssh`) directly. Never wrap them in custom Python CLIs or error-truncating shell layers.

---

## 1. Lab Hardware Inventory (`boards/*.toml`)

| Board Manifest | SSH Host | Family | Variant | `LED_STATUS` | `LED_USER` | `BUTTON_USER` | Deterministic `uart_device` (`/dev/serial/by-id/...`) | Companion `recovery_uart_device` (ESP32-C6 `EN`/RTS) |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [`boards/PROBE00000000002.toml`](boards/PROBE00000000002.toml) | `lab-host-01` | `rp2040` | `pico` | GPIO 25 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__PROBE00000000002-if01` | — |
| [`boards/PROBE00000000001.toml`](boards/PROBE00000000001.toml) | `lab-host-01` | `rp2350` | `pico2_w` | GPIO 16 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__PROBE00000000001-if01` | — |
| [`boards/PROBE00000000003.toml`](boards/PROBE00000000003.toml) | `lab-host-01` | `rp2350` | `pico2_w` | GPIO 16 | GPIO 14 | GPIO 15 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__PROBE00000000003-if01` | — |
| [`boards/02:00:00:00:00:05.toml`](boards/02:00:00:00:00:05.toml) | `lab-host-02` | `esp32c6` | — | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_02:00:00:00:00:05-if00` | `/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_00000000000000000000000000000003-if00-port0` |
| [`boards/02:00:00:00:00:02.toml`](boards/02:00:00:00:00:02.toml) | `lab-host-02` | `esp32c6` | — | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_02:00:00:00:00:02-if00` | `/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_00000000000000000000000000000004-if00-port0` |
| [`boards/02:00:00:00:00:01.toml`](boards/02:00:00:00:00:01.toml) | `lab-host-02` | `esp32c6` | — | GPIO 8 | GPIO 14 | GPIO 9 (`pull=up`, `active=low`) | `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_02:00:00:00:00:01-if00` | `/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_00000000000000000000000000000001-if00-port0` |

---

## 2. Target Specifications, Memory Maps, & Silicon Quirks

| Family | Core / Arch | Flash Region & Boot Rule | SRAM Region & Boot Rule | Watchdog Clear | GPIO Pins & Variant Reservations | Remote OpenOCD Binary & Base Flags |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`rp2040`** | `cortex-m0plus` (`EM_ARM = 40`) | `0x10000000` (`2 MiB`, ends `0x10200000`). Must start with 256-byte `boot2` block (`CRC32/MPEG-2` at offset `252`), vector table at `0x10000100`. | `0x20000000` (`264 KiB`, ends `0x20042000`). Vector table `[SP, Reset_Handler]` at `0x20000000`; set `VTOR` (`0xe000ed08`), `sp`, and `pc = reset & ~1`. | `0x4005b000` (write `0x40000000`) | `0..29` (30 pins). Reserved: `pico` = `{23, 24, 29}`, `pico_w` = `{23, 24, 25, 29}`. | `openocd -c 'adapter serial <SERIAL>' -f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0' -c 'adapter speed 5000' -f target/rp2040.cfg` |
| **`rp2350`** | `cortex-m33` (`EM_ARM = 40`) | `0x10000000` (`4 MiB`, ends `0x10400000`). Vector table at `0x10000000`; must contain a 4-byte aligned PICOBIN `IMAGE_DEF` (`0xffffded3`..`0xab123579`) in first `4 KiB`. | `0x20000000` (`520 KiB`, ends `0x20082000`). Vector table `[SP, Reset_Handler]` at `0x20000000`; set `VTOR` (`0xe000ed08`), `sp`, and `pc = reset & ~1`. | `0x400db000` (write `0x40000000`) | `0..29` (30 pins on QFN-60 Pico 2). Reserved: `pico2` = `{23, 24, 29}`, `pico2_w` = `{23, 24, 25, 29}`. | `openocd-rpi -c 'adapter serial <SERIAL>' -f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0' -f target/rp2350.cfg -c 'adapter speed 5000'` |
| **`esp32c6`** | `riscv32` (`rv32imac_zicsr`, `EM_RISCV = 243`) | — (SRAM execution used for bare-metal targets) | `0x40800000`–`0x4086e610` (`440 KiB` usable HP SRAM; `0x4086e610`–`0x4087ffff` is **reserved by the ROM bootloader**). Entry point `esp32c6_entry` at `0x40800000`. | — | `0..30` (31 pins). | `openocd-esp32 -c 'adapter serial <SERIAL>' -f board/esp32c6-builtin.cfg` + [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg) |

### Critical Silicon & Debugger Quirks
1. **ESP32-C6 OpenOCD `a0` Clobber ([`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg))**:
   - `openocd-esp32`'s `examine()` probes unsupported `vlenb`/`mtopi` CSRs, triggering a Debug Mode exception in the ESP32-C6 Debug ROM (`0x20000000`) that overwrites `a0` (`x10`) with `0x20000000` and briefly resumes the hart unless `examine-start`/`examine-end` hooks save and restore `a0`. Always include [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg) when attaching to an ESP32-C6 target.
2. **Cortex-M SRAM Boot ([`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg))**:
   - OpenOCD's `load_image` loads ELF segments into SRAM but **does not set `PC`, `SP`, or `VTOR`**. Either use [`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg)'s `sram_boot_cortex_m` proc (which disables the watchdog, reads `[SP, Reset_Handler]` from `0x20000000` via `read_memory`, writes `VTOR = 0x20000000`, and sets `sp`/`pc`) or load via `gdb-multiarch`.
3. **GDB Pipe Ordering, `gdb_memory_map disable`, & `monitor resume` on Detach**:
   - When connecting `gdb-multiarch` to OpenOCD via `target extended-remote | ssh ...`, always pass `-c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null'` as the **first** `-c` flag:
     - Putting `log_output /dev/null` first prevents earlier Tcl commands (`transport select swd`, `set USE_CORE 0`) from echoing `swd` / `0` onto `stdout` and corrupting the GDB Remote Serial Protocol pipe.
     - Passing `gdb_memory_map disable` prevents OpenOCD's `rp2040_flash` driver from running a QSPI flash-probe algorithm in the RP2040/RP2350 Bootrom (`0x0000018a`) on the target CPU during GDB connect (which otherwise hijacks `PC` out of SRAM).
     - Always run `-ex "monitor resume"` before `-ex "detach"` so the target continues executing after GDB disconnects.

---

## 3. Direct Standard-Tool Recipes

### A. Discover Connected Probes & Serial Devices
```bash
ssh lab-host-01 ls -l /dev/serial/by-id/
ssh lab-host-02 ls -l /dev/serial/by-id/
```

### B. Inspect ELF Segments, Symbols, & Disassembly Locally
```bash
arm-none-eabi-readelf -h -l build/rp2040/sram/firmware.elf
arm-none-eabi-nm -n build/rp2040/sram/firmware.elf
arm-none-eabi-objdump -d -S build/rp2040/sram/firmware.elf
```

### C. Program Flash (RP2040 / RP2350)
```bash
# RP2040 Flash
ssh lab-host-01 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd -c "adapter serial PROBE00000000002" -f interface/cmsis-dap.cfg -c "transport select swd" -c "set USE_CORE 0" -c "adapter speed 5000" -f target/rp2040.cfg -c "program $d/image.elf verify reset exit"' < build/rp2040/flash/firmware.elf

# RP2350 Flash
ssh lab-host-01 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd-rpi -c "adapter serial PROBE00000000001" -f interface/cmsis-dap.cfg -c "transport select swd" -c "set USE_CORE 0" -f target/rp2350.cfg -c "adapter speed 5000" -c "program $d/image.elf verify reset exit"' < build/rp2350/flash/firmware.elf
```

### D. Load & Boot in SRAM via OpenOCD (`cortex-m-sram.cfg` / `esp32c6-quirks.cfg`)
```bash
# RP2040 SRAM (watchdog clear = 0x4005b000)
ssh lab-host-01 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd -c "adapter serial PROBE00000000002" -f interface/cmsis-dap.cfg -c "transport select swd" -c "set USE_CORE 0" -c "adapter speed 5000" -f target/rp2040.cfg -c "init; reset halt; mww 0x4005b000 0x40000000; load_image $d/image.elf; verify_image $d/image.elf; lassign [read_memory 0x20000000 32 2] sp_val reset_val; mww 0xe000ed08 0x20000000; reg sp [format 0x%08x \$sp_val]; reg pc [format 0x%08x [expr {\$reset_val & ~1}]]; resume; shutdown"' < build/rp2040/sram/firmware.elf

# RP2350 SRAM (watchdog clear = 0x400db000)
ssh lab-host-01 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd-rpi -c "adapter serial PROBE00000000001" -f interface/cmsis-dap.cfg -c "transport select swd" -c "set USE_CORE 0" -f target/rp2350.cfg -c "adapter speed 5000" -c "init; reset halt; mww 0x400db000 0x40000000; load_image $d/image.elf; verify_image $d/image.elf; lassign [read_memory 0x20000000 32 2] sp_val reset_val; mww 0xe000ed08 0x20000000; reg sp [format 0x%08x \$sp_val]; reg pc [format 0x%08x [expr {\$reset_val & ~1}]]; resume; shutdown"' < build/rp2350/sram/firmware.elf

# ESP32-C6 SRAM (entry = 0x40800000)
ssh lab-host-02 'd=$(mktemp -d) && trap "rm -rf $d" EXIT && cat > "$d/image.elf" && openocd-esp32 -c "adapter serial 02:00:00:00:00:05" -f board/esp32c6-builtin.cfg -c "init; reset halt; load_image $d/image.elf; verify_image $d/image.elf; reg pc 0x40800000; resume; shutdown"' < build/esp32c6/sram/firmware.elf
```

### E. Source- & Struct-Aware Debugging & DLT RPC via `gdb-multiarch`
When firmware is compiled with `-g`, `gdb-multiarch` resolves all symbols and C struct definitions directly from DWARF debug info:
```bash
# RP2040 — Inspect registers, tick_ms, and the DLT trace_ringbuffer C struct:
gdb-multiarch -q -batch build/rp2040/sram/firmware.elf \
  -ex "target extended-remote | ssh lab-host-01 \"openocd -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial PROBE00000000002' -f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0' -c 'adapter speed 5000' -f target/rp2040.cfg\"" \
  -ex "info reg pc sp" \
  -ex "p tick_ms" \
  -ex "p trace_ringbuffer" \
  -ex "monitor resume" \
  -ex "detach"

# RP2350 — Inspect registers, tick_ms, and trace_ringbuffer:
gdb-multiarch -q -batch build/rp2350/sram/firmware.elf \
  -ex "target extended-remote | ssh lab-host-01 \"openocd-rpi -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial PROBE00000000001' -f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0' -f target/rp2350.cfg -c 'adapter speed 5000'\"" \
  -ex "info reg pc sp" \
  -ex "p tick_ms" \
  -ex "p trace_ringbuffer" \
  -ex "monitor resume" \
  -ex "detach"

# ESP32-C6 — Attach with examine-start/examine-end a0 preservation and inspect state:
gdb-multiarch -q -batch build/esp32c6/sram/firmware.elf \
  -ex "target extended-remote | ssh lab-host-02 \"openocd-esp32 -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial 02:00:00:00:00:05' -f board/esp32c6-builtin.cfg -c 'esp32c6 configure -event examine-start { irscan esp32c6.tap0 0x11; foreach v {0x4000000006 0x4200000006 0x5c0088402a 0x1000000001} { drscan esp32c6.tap0 41 \\\$v; runtest 100 }; set r 0x[drscan esp32c6.tap0 41 0]; set ::_a0 [expr {(\\\$r >> 2) & 0xffffffff}] }' -c 'esp32c6 configure -event examine-end { riscv dmi_write 0x04 \\\$::_a0; riscv dmi_write 0x17 0x23100a }'\"" \
  -ex "info reg pc sp a0" \
  -ex "p tick_ms" \
  -ex "p trace_ringbuffer" \
  -ex "monitor resume" \
  -ex "detach"

# Inject a DLT RPC request (0x0301 switch-mode -> 1 = DLT_MODE_MANUAL) directly via C struct assignment in GDB:
gdb-multiarch -q -batch build/rp2040/sram/firmware.elf \
  -ex "target extended-remote | ssh lab-host-01 \"openocd -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial PROBE00000000002' -f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0' -c 'adapter speed 5000' -f target/rp2040.cfg\"" \
  -ex "set {unsigned char[30]}(&rpc_ringbuffer.slots[rpc_ringbuffer.tail][0]) = {0x35, 0, 0, 30, 'E', 'C', 'U', '1', 0, 0, 0, 0, 0x40, 1, 'A', 'P', 'P', '1', 'S', 'T', 'A', 'T', 1, 3, 0, 0, 1, 0, 0, 0}" \
  -ex "set rpc_ringbuffer.lengths[rpc_ringbuffer.tail] = 30" \
  -ex "set rpc_ringbuffer.tail = (rpc_ringbuffer.tail + 1) % rpc_ringbuffer.capacity" \
  -ex "set rpc_ringbuffer.count = rpc_ringbuffer.count + 1" \
  -ex "set rpc_ringbuffer.write_count = rpc_ringbuffer.write_count + 1" \
  -ex "monitor resume" \
  -ex "shell sleep 0.1" \
  -ex "monitor halt" \
  -ex "p rpc_ringbuffer.count" \
  -ex "p trace_rpc.mode" \
  -ex "monitor resume" \
  -ex "detach"
```

### F. UART Stream Capture & Out-of-Band ESP32-C6 Reset Recovery
```bash
# Read raw bytes from a board's deterministic /dev/serial/by-id/ UART path:
ssh lab-host-01 'DEV="/dev/serial/by-id/usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__PROBE00000000002-if01"; stty -F "$DEV" 115200 raw -echo && timeout 1.0 head -c 128 "$DEV" | xxd'

# Recover an ESP32-C6 board whose USB-JTAG (303a:1001) disappeared by pulsing EN via its paired CP2102N recovery UART:
ssh lab-host-02 'python3 -c "import fcntl, termios, time; fd = open(\"/dev/serial/by-id/usb-Silicon_Labs_CP2102N_USB_to_UART_Bridge_Controller_00000000000000000000000000000003-if00-port0\", \"rb\"); fcntl.ioctl(fd, termios.TIOCMBIS, int.to_bytes(termios.TIOCM_RTS, 4, \"little\")); time.sleep(0.1); fcntl.ioctl(fd, termios.TIOCMBIC, int.to_bytes(termios.TIOCM_RTS, 4, \"little\"))"'
```
