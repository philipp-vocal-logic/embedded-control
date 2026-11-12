# `embedded-control` — Lab Hardware Inventory & Routing Rules

> **Principle (DO NOT ASSUME, MEASURE FACTS — KISS & YAGNI)**: **Live silicon is the only source of truth.** Never assume two boards in the same family share the same package, flash, or pinout, and never trust static config files or unverified prose over live hardware. Measure hardware facts (debug TAP/DPIDR, chip/package eFuses, flash JEDEC IDs, and GPIO state) directly using the standard embedded toolchain (`openocd`, `openocd-rpi`, `openocd-esp32`, `gdb-multiarch`, `arm-none-eabi-readelf`, `arm-none-eabi-nm`, `arm-none-eabi-objdump`, `riscv64-unknown-elf-readelf`, `riscv64-unknown-elf-nm`, `riscv64-unknown-elf-objdump`, `stty`, `ssh`). Never wrap them in custom Python CLIs, shims, or error-truncating shell layers.

---

## 1. Untracked Timestamped Discovery Cache (`boards/<variant>-<probe_serial>.toml`)

Universal silicon, variant, and debugger facts live in Git under [`quirks/`](quirks) and [`openocd/`](openocd). By contrast, `boards/<variant>-<probe_serial>.toml` is an **untracked, gitignored local discovery cache** representing a point-in-time measurement (`measured_at` in ISO-8601 UTC) of which target and USB serial devices were observed on which SSH `<host>`.

Each cached manifest in `boards/<variant>-<probe_serial>.toml` (where `<variant>` follows `<family>_<variant_slug>`, e.g. `rp2040_pico`, `rp2350_pico2_w`, `esp32c6_fh4`, `esp32c6_qfn40`) contains only `[board]`:

```toml
[board]
measured_at = "<YYYY-MM-DDTHH:MM:SSZ>"
host = "<host>"
family = "<family>"
variant = "<variant>"
probe_serial = "<probe_serial>"
uart_device = "/dev/serial/by-id/<deterministic_usb_uart_id>"
# recovery_uart_device = "/dev/serial/by-id/<paired_cp2102n_id>"  # esp32c6 only
```

Hard-wired PCB peripherals (e.g. on-board status LED or boot button) are documented per variant in [`quirks/<family>.md`](quirks). Transient external breadboard or test-rig wiring must never be stored in `boards/*.toml` or assumed as hardware truth.

---

## 2. Target Workflow (On-Demand Context & Live Verification)

Before flashing, booting, debugging, or capturing UART output on any board:

1. **Read [`quirks/<family>.md`](quirks)** ([`quirks/rp2040.md`](quirks/rp2040.md), [`quirks/rp2350.md`](quirks/rp2350.md), [`quirks/esp32c6.md`](quirks/esp32c6.md)) for that family's machine-readable TOML spec, silicon/debugger quirks ([`openocd/cortex-m-sram.cfg`](openocd/cortex-m-sram.cfg), [`openocd/esp32c6-quirks.cfg`](openocd/esp32c6-quirks.cfg) — substitute `<repo>` with this repository root when invoking from external firmware trees), and copy-pasteable `openocd`, `gdb-multiarch`, and `stty` recipes. Consult [`SETUP.md`](SETUP.md) only for one-time host provisioning, cold-start `/dev/serial/by-id/` mapping, or external repo integration.
2. **Inspect or populate `boards/<variant>-<probe_serial>.toml` and verify against live hardware**:
   - Treat `boards/<variant>-<probe_serial>.toml` as a cached observation from `measured_at`, not permanent truth (USB cables and external SWD probes can move between hosts or targets).
   - If `boards/*.toml` is missing or stale, discover candidate SSH `<host>` aliases from `~/.ssh/config`, enumerate `/dev/serial/by-id/` over SSH (`ssh <host> 'ls -1 /dev/serial/by-id/'`), measure the live silicon/variant/flash IDs (and pair `recovery_uart_device` on ESP32-C6) using `# recipe: measure` in [`quirks/<family>.md`](quirks), and write or refresh `boards/<variant>-<probe_serial>.toml` with `measured_at = "$(date -u +%Y-%m-%dT%H:%M:%SZ)"`.
3. **Verify hardware facts after any doc or cache change** by running `uv run pytest` (offline TOML/recipe schema, `bash -n`, gitignore, and leak checks — also enforced by `.githooks/pre-commit`) and `HW_LIVE=1 uv run pytest` (live execution of Markdown recipes across cached `boards/*.toml` manifests; exclude powered-off lab servers via `-k "not <offline_host>"`).
