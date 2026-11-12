# `embedded-control` — Host Provisioning, Cold-Start Discovery, & Cross-Repo Setup

One-time setup reference for workstations, remote SSH lab hosts (`<host>`), cold-start `boards/*.toml` discovery, and external firmware repositories. Do not load this file during routine target debugging unless provisioning a host or troubleshooting missing tools/permissions.

---

## 1. Workstation `apt` Packages

```bash
sudo apt-get install -y \
  gdb-multiarch \
  binutils-arm-none-eabi gcc-arm-none-eabi \
  binutils-riscv64-unknown-elf gcc-riscv64-unknown-elf \
  xxd openssh-client
```

Verified baseline: `gdb-multiarch` ($\ge 15.1$), `binutils-arm-none-eabi` (`2.42`), `gcc-arm-none-eabi` ($\ge 13.2.1$), `binutils-riscv64-unknown-elf` (`2.42`), `gcc-riscv64-unknown-elf` ($\ge 13.2.0$).

---

## 2. Lab Host (`<host>`) Toolchain & USB Permissions

### A. Base Runtime, `openocd` (`rp2040`), & Shared `udev` Rules
Install stock `openocd` (`0.12.0`) on **all** lab hosts (even RP2350- or ESP32-C6-only servers) so `/lib/udev/rules.d/60-openocd.rules` grants non-root USB access to CMSIS-DAP (`2e8a:000c`) and Espressif USB-JTAG (`303a:1001`), and ensure the SSH user is in `dialout` and `plugdev`:

```bash
sudo apt-get install -y openocd libhidapi-hidraw0 libusb-1.0-0 libudev1 coreutils python3
sudo usermod -aG dialout,plugdev "$USER"
sudo udevadm control --reload-rules && sudo udevadm trigger
```

> **Lock File Note (`fs.protected_regular = 2`)**: All recipes serialize hardware access via `flock -w 10 '/tmp/probe-<probe_serial>.lock'`. On Linux kernels with `fs.protected_regular = 2` (Ubuntu 24.04+ default), `/tmp` sticky-bit protection blocks `O_CREAT` across distinct UIDs; use a single shared lab SSH user per `<host>` or clean stale `/tmp/probe-*.lock` files when switching accounts.

### B. RP2350 `openocd-rpi` (`Open On-Chip Debugger 0.12.0+dev-gcf9c0b4`)
Stock `openocd 0.12.0` lacks `target/rp2350.cfg`. Build Raspberry Pi's fork at pinned commit `cf9c0b41cd5c45b2faf01b4fd1186f160342b7b7` and expose `/usr/local/bin/openocd-rpi`:

```bash
sudo apt-get install -y git autoconf automake libtool pkg-config texinfo libhidapi-dev libusb-1.0-0-dev libudev1
git clone https://github.com/raspberrypi/openocd.git /tmp/openocd-rpi-src && cd /tmp/openocd-rpi-src
git checkout cf9c0b41cd5c45b2faf01b4fd1186f160342b7b7 && ./bootstrap
./configure --prefix=/opt/openocd-rpi --enable-cmsis-dap --enable-internal-jimtcl --disable-werror
make -j"$(nproc)" && sudo make install && sudo ln -sf /opt/openocd-rpi/bin/openocd /usr/local/bin/openocd-rpi
```

### C. ESP32-C6 `openocd-esp32` (`Open On-Chip Debugger v0.12.0-esp32-20260831`)
Expose Espressif's pinned `v0.12.0-esp32-20260831` release (`sha256: 89dcf8efc32296fa5c1f1cfb0268b82a2f14ce9b9cdcf76e817c51365aee6e5a`) as `/usr/local/bin/openocd-esp32` (either extracted under `/opt/openocd-esp32` as below, or via an `exec` wrapper script pointing to `.espressif/tools/openocd-esp32/v0.12.0-esp32-20260831/openocd-esp32/bin/openocd`):

```bash
sudo apt-get install -y openocd libusb-1.0-0 libudev1 coreutils python3 curl
curl -fsSL https://github.com/espressif/openocd-esp32/releases/download/v0.12.0-esp32-20260831/openocd-esp32-linux-amd64-0.12.0-esp32-20260831.tar.gz -o /tmp/openocd-esp32.tar.gz
echo "89dcf8efc32296fa5c1f1cfb0268b82a2f14ce9b9cdcf76e817c51365aee6e5a  /tmp/openocd-esp32.tar.gz" | sha256sum -c -
sudo rm -rf /opt/openocd-esp32 && sudo tar -xzf /tmp/openocd-esp32.tar.gz -C /opt && sudo ln -sf /opt/openocd-esp32/bin/openocd /usr/local/bin/openocd-esp32
```

---

## 3. Cold-Start Discovery (`/dev/serial/by-id/` $\rightarrow$ `boards/*.toml`)

1. Enumerate candidate SSH hosts from `~/.ssh/config` and list deterministic serial symlinks:
   ```bash
   ssh <host> 'ls -1 /dev/serial/by-id/'
   ```
2. Map USB serial symlinks to `<probe_serial>` and measure live silicon:
   - **CMSIS-DAP Debug Probe** (`usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__<SERIAL>-if01`):
     - `probe_serial = "<SERIAL>"`, `uart_device = "/dev/serial/by-id/usb-Raspberry_Pi_Debug_Probe__CMSIS-DAP__<SERIAL>-if01"`.
     - Run `# recipe: measure` from [`quirks/rp2040.md`](quirks/rp2040.md) (`openocd`) or [`quirks/rp2350.md`](quirks/rp2350.md) (`openocd-rpi`) to measure `DPIDR`, `SYSINFO_CHIP_ID`, and `GP29_CS0`/`GP29_CS1` (`1`/`1` = `_pico` / `_pico2`; `0`/`1` = `_pico_w` / `_pico2_w`).
   - **ESP32-C6 Built-in USB-JTAG** (`usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00`):
     - `probe_serial = "<MAC>"`, `uart_device = "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00"`.
     - Run `# recipe: measure` from [`quirks/esp32c6.md`](quirks/esp32c6.md) to distinguish `esp32c6_fh4` vs. `esp32c6_qfn40` (`PKG_VERSION` eFuse + SPI1 `RDID`).
     - Empirically pair `recovery_uart_device` (`usb-Silicon_Labs_CP2102N_...`) by running `# recipe: recover-reset` on one candidate CP2102N at a time and observing which `<MAC>` re-enumerates (or emits `ESP-ROM:esp32c6` at `115200` baud).

---

## 4. External Firmware Repository Integration

Recipes in [`quirks/*.md`](quirks) expand `<repo>/openocd/...` so they work directly from external firmware directories where `build/<family>/...` resides. Add a single on-demand pointer in `<firmware_repo>/AGENTS.md` (substituting `<repo>` with the absolute path to this checkout):

```markdown
- **Hardware flashing, debugging, & UART**: Before touching lab hardware, read `<repo>/AGENTS.md` and use `<repo>/quirks/<family>.md` + `<repo>/boards/*.toml`.
```
