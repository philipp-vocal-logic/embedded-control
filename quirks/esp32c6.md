# `esp32c6` — Target Specifications, Quirks, & Direct Toolchain Recipes

> **Board Discovery Cache**: Look up cached `<host>`, `<probe_serial>`, `<uart_device>`, `<recovery_uart_device>`, `variant`, and `measured_at` in untracked `boards/esp32c6_*.toml`, and verify against live silicon before assuming topology is unchanged.

---

## 1. Target Specifications & Memory Map

| Property | Specification |
| :--- | :--- |
| **Core / Architecture** | `riscv32` (`rv32imac_zicsr`, `EM_RISCV = 243`, `misa = 0x40903105`) |
| **Shared Silicon & Debug IDs** | `debug_identifier = 0x0000dc25` (`JTAG tap/device ID`), `SYSCON_DATE_REG` (`0x600953fc`) `= 0x02206110`, Silicon revision `v0.2` |
| **Variant `esp32c6_fh4`** | `ESP32-C6FH4 (QFN32)` (`ESP32-C6-MINI-1`): `0x600b0850 = 0x19080000` (`PKG_VERSION = 1`), `0x600b0854 = 0x00000029` (`FLASH_CAP = 1`), SPI1 JEDEC `RDID = 0x164046` (`4 MiB` in-package XMC SiP flash) |
| **Variant `esp32c6_qfn40`** | `ESP32-C6 (QFN40)` (`ESP32-C6-WROOM-1-N8`): `0x600b0850 = 0x18080000` (`PKG_VERSION = 0`), `0x600b0854 = 0x00000000` (`FLASH_CAP = 0`), SPI1 JEDEC `RDID = 0x1740c8` (`8 MiB` external GigaDevice flash) / `RDID = 0x174020` (`8 MiB` external XMC flash) |
| **Hardware Debug Resources** | `transport = jtag`, `4` hardware breakpoints, `4` watchpoints |
| **Flash Region** | — (SRAM execution used for bare-metal targets) |
| **SRAM Region & Boot Rule** | `0x40800000`–`0x4086e610` (`440 KiB` usable HP SRAM; **`0x4086e610`–`0x4087ffff` is reserved by the ROM bootloader**). Entry point `esp32c6_entry` at `0x40800000`. |
| **GPIO & Pad Base** | `IO_MUX_BASE = 0x60090000`, `GPIO_BASE = 0x60091000`, pins `0..30` (`31` internal pads). Reserved/unbonded: `esp32c6_fh4` = `{10, 11, 12, 13, 24..30}`, `esp32c6_qfn40` = `{12, 13, 14, 24..30}`. |
| **Hard-Wired PCB Peripherals** | `esp32c6_fh4` (`ESP32-C6-DevKitM-1`) & `esp32c6_qfn40` (`ESP32-C6-DevKitC-1`): `BOOT` button on `GPIO9` (`in`, active-low, hardware pull-up; boot strapping pin); on-board status indicator on `GPIO8` (`WS2812` addressable RGB LED on stock Espressif DevKits, or discrete active-high LED on carrier rigs). Any LED on `GPIO10` or `GPIO14` is external rig wiring. |
| **Remote OpenOCD Command (`<host>`)** | `openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c "$(cat openocd/esp32c6-quirks.cfg)"` |
| **Verified Probe Version (`<host>`)** | `Open On-Chip Debugger v0.12.0-esp32-20260831` (`openocd-esp32`; `apt` runtime: `openocd libusb-1.0-0 libudev1 coreutils python3`) |
| **Workstation `apt` Packages** | `gdb-multiarch` ($\ge 15.1$), `binutils-riscv64-unknown-elf` (`2.42`), `gcc-riscv64-unknown-elf` ($\ge 13.2.0`), `xxd`, `openssh-client` |

---

## 2. Critical Silicon & Debugger Quirks

1. **Package & Pin Bonding Differences (`esp32c6_fh4` QFN32 vs `esp32c6_qfn40` QFN40)**:
   - Both variants share USB-Serial/JTAG on `GPIO12`–`13` and SPI0/1 flash on `GPIO24`–`30`.
   - On `esp32c6_fh4` (`QFN32` with `4 MiB` in-package SiP flash), `GPIO10` and `GPIO11` are **not bonded out** to package pins (`GPIO14` is bonded out).
   - On `esp32c6_qfn40` (`QFN40` without in-package flash), `GPIO14` is **not bonded out** to any package pin (`GPIO10` and `GPIO11` are bonded out).
2. **ESP32-C6 OpenOCD `a0` Clobber ([`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg)) & Pinned Provenance**:
   - In `Open On-Chip Debugger v0.12.0-esp32-20260831`, `examine()` probes unsupported `vlenb`/`mtopi` CSRs, triggering a Debug Mode exception in the ESP32-C6 Debug ROM (`0x20000000`) that overwrites `a0` (`x10`) with `0x20000000` and briefly resumes the hart unless `examine-start`/`examine-end` hooks save and restore `a0`.
   - [`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg) is written with `[set ...]` (no `$` variables), so `-c "$(cat openocd/esp32c6-quirks.cfg)"` (or `-c '$(cat openocd/esp32c6-quirks.cfg)'` inside GDB's `target extended-remote | ssh ...`) expands locally on the host and runs remotely over SSH without any `\$` / `\\\$` escaping.
   - Verified `openocd-esp32` release provenance (`v0.12.0-esp32-20260831`, `sha256: 89dcf8efc32296fa5c1f1cfb0268b82a2f14ce9b9cdcf76e817c51365aee6e5a`):
     ```bash
     sudo apt-get install -y libusb-1.0-0 libudev1 coreutils python3 curl
     curl -fsSL https://github.com/espressif/openocd-esp32/releases/download/v0.12.0-esp32-20260831/openocd-esp32-linux-amd64-0.12.0-esp32-20260831.tar.gz -o /tmp/openocd-esp32.tar.gz
     echo "89dcf8efc32296fa5c1f1cfb0268b82a2f14ce9b9cdcf76e817c51365aee6e5a  /tmp/openocd-esp32.tar.gz" | sha256sum -c -
     sudo rm -rf /opt/openocd-esp32 && sudo tar -xzf /tmp/openocd-esp32.tar.gz -C /opt && sudo ln -sf /opt/openocd-esp32/bin/openocd /usr/local/bin/openocd-esp32
     ```
3. **ROM Bootloader SRAM Ceiling (`0x4086e610`)**:
   - Never link sections or place stack above `0x4086e610`; `0x4086e610`–`0x4087ffff` is used by the ESP32-C6 ROM bootloader.
4. **GDB Pipe Ordering, `gdb_memory_map disable`, & `monitor resume` on Detach**:
   - When connecting `gdb-multiarch` to `openocd-esp32` via `target extended-remote | ssh ...`, pass `-c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null'` as the **first** `-c` flag so Tcl output doesn't corrupt the GDB RSP pipe.
   - Always run `-ex "monitor resume"` before `-ex "detach"` so the target continues executing after GDB disconnects.
5. **Out-of-Band `EN` Recovery via Paired CP2102N (`recovery_uart_device`)**:
   - If the built-in USB-JTAG (`303a:1001`) disappears because firmware wedged the core or reconfigured USB pins, pulse `EN` via RTS on the board's paired `recovery_uart_device` from `boards/esp32c6_*.toml`. Never hardcode another board's CP2102N serial.

---

## 3. Direct Standard-Tool Recipes

Replace `<host>`, `<probe_serial>`, `<uart_device>`, and `<recovery_uart_device>` with the live-verified values from `boards/esp32c6_*.toml`.

### A. Inspect ELF Segments, Symbols, & Disassembly Locally
```bash
riscv64-unknown-elf-readelf -h -l build/esp32c6/sram/firmware.elf
riscv64-unknown-elf-nm -n build/esp32c6/sram/firmware.elf
riscv64-unknown-elf-objdump -d -S build/esp32c6/sram/firmware.elf
```

### B. Load & Boot in SRAM via OpenOCD ([`openocd/esp32c6-quirks.cfg`](../openocd/esp32c6-quirks.cfg))
```bash
ssh <host> "d=\$(mktemp -d) && trap 'rm -rf \"\$d\"' EXIT && cd \"\$d\" && cat > image.elf && openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat openocd/esp32c6-quirks.cfg)' -c 'init; sram_boot_esp32c6 image.elf; shutdown'" < build/esp32c6/sram/firmware.elf
```

### C. Source- & Struct-Aware Debugging via `gdb-multiarch` (with `a0` Preservation)
```bash
gdb-multiarch -q -batch build/esp32c6/sram/firmware.elf \
  -ex "target extended-remote | ssh <host> \"openocd-esp32 -c 'gdb_port pipe; gdb_memory_map disable; log_output /dev/null' -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat openocd/esp32c6-quirks.cfg)'\"" \
  -ex "info reg pc sp a0" \
  -ex "monitor resume" \
  -ex "detach"
```

### D. UART Stream Capture & Out-of-Band Reset Recovery
```bash
# Read raw bytes from the board's deterministic /dev/serial/by-id/ UART path:
ssh <host> 'DEV="<uart_device>"; stty -F "$DEV" 115200 raw -echo && timeout 1.0 head -c 128 "$DEV" | xxd'

# Recover an ESP32-C6 board whose USB-JTAG (303a:1001) disappeared by pulsing EN via its paired CP2102N recovery_uart_device:
ssh <host> 'python3 -c "import fcntl, os, termios, time; fd = os.open(\"<recovery_uart_device>\", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK); fcntl.ioctl(fd, termios.TIOCMBIS, int.to_bytes(termios.TIOCM_RTS, 4, \"little\")); time.sleep(0.1); fcntl.ioctl(fd, termios.TIOCMBIC, int.to_bytes(termios.TIOCM_RTS, 4, \"little\")); os.close(fd)"'
```

### E. Measure Silicon, eFuse Package, & SPI1 Flash JEDEC IDs via OpenOCD
```bash
ssh <host> "openocd-esp32 -c 'adapter serial <probe_serial>' -f board/esp32c6-builtin.cfg -c '$(cat openocd/esp32c6-quirks.cfg)' -c 'init; halt; echo [mdw 0x600b0844 2]; echo [mdw 0x600b0850 2]; echo [mdw 0x600953fc 1]; set c1 [mrw 0x60003008]; set u1 [mrw 0x60003018]; set u2 [mrw 0x60003020]; mww 0x60003008 0; mww 0x60003028 23; mww 0x60003018 0x90000000; mww 0x60003020 0x7000009f; mww 0x60003058 0; mww 0x60003000 0x40000; sleep 10; echo [format \"RDID=0x%06x\" [expr {[mrw 0x60003058] & 0xffffff}]]; mww 0x60003008 [set c1]; mww 0x60003018 [set u1]; mww 0x60003020 [set u2]; resume; shutdown'"
```
