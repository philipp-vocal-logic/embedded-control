"""USB probe discovery, OpenOCD capability interrogation, and target register/memory debugging."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

from embedded_control.config import load_board
from embedded_control.model import (
    DEVICE_PATTERN,
    EM_RISCV,
    FAMILY_SPECS,
    TOKEN_PATTERN,
    CapabilityProfile,
    DebugSnapshot,
    DiscoveredProbe,
    DiscoveryReport,
    FamilySpec,
    ProbeError,
    parse_elf_symbol,
)
from embedded_control.probe import (
    CommandRunner,
    build_ssh_argv,
    collect_memory_history,
    parse_memory_words,
    read_ints,
    read_registers,
    resolve_execution_source,
    run_checked_ssh,
    run_openocd,
    run_ssh_command,
)

KNOWN_DEBUG_USB_IDS = frozenset(spec.vendor_product for spec in FAMILY_SPECS.values())
SYSFS_DISCOVER_SCRIPT = (
    "for d in /sys/bus/usb/devices/*; do "
    '[ -f "$d/idVendor" ] && [ -f "$d/serial" ] && '
    'printf "%s:%s\\t%s\\t%s\\t%s\\n" "$(cat "$d/idVendor")" "$(cat "$d/idProduct")" '
    '"$(cat "$d/serial")" "$(cat "$d/product" 2>/dev/null)" '
    '"$(ls "$d"/*/tty 2>/dev/null | head -n 1)"; '
    "done; true"
)
RP_PADS_BLOCK_FOOTER = 0x70616430
RP_ATOMIC_CLEAR_OFFSET = 0x3000
ESP32C6_IOMUX_DATE_WORD = 0x02201060

DPIDR_OR_TAP_PATTERN = re.compile(r"(SWD DPIDR|tap/device found:)\s+(0x[0-9a-fA-F]{8})")
CORTEX_CORE_PATTERN = re.compile(
    r"(Cortex-M0\+|Cortex-M33)\s+r\dp\d\s+processor detected[\s\S]*?"
    r"target has (\d+) breakpoints, (\d+) watchpoints"
)
RISCV_CORE_PATTERN = re.compile(r"Examined RISC-V core[\s\S]*?Found (\d+) triggers")


def _parse_probe_line(line: str) -> DiscoveredProbe | None:
    parts = line.split("\t")
    if len(parts) < 3:
        return None
    vendor_product, probe_serial = parts[0].strip().lower(), parts[1].strip()
    if vendor_product not in KNOWN_DEBUG_USB_IDS or TOKEN_PATTERN.match(probe_serial) is None:
        return None
    tty = parts[3].strip() if len(parts) > 3 else ""
    device = f"/dev/{tty}" if tty and not tty.startswith("/dev/") else tty
    if device and DEVICE_PATTERN.match(device) is None:
        return None
    return DiscoveredProbe(vendor_product, probe_serial, parts[2].strip() or vendor_product, device)


def discover_probes(host: str, runner: CommandRunner = run_ssh_command) -> DiscoveryReport:
    """Enumerate connected USB debug probes on host via sysfs, failing fast if none exist."""
    raw = run_checked_ssh(runner, build_ssh_argv(host, SYSFS_DISCOVER_SCRIPT))
    output = raw.decode(errors="replace")
    probes = tuple(
        probe for line in output.splitlines() if (probe := _parse_probe_line(line)) is not None
    )
    if not probes:
        raise ProbeError(f"no supported USB debug probes found on host '{host}'")
    return DiscoveryReport(resolve_execution_source(runner), host.strip(), probes)


def discover_probe_device(
    board_path: Path, host: str, runner: CommandRunner = run_ssh_command
) -> str:
    """Resolve the remote /dev/tty* device matching a board's USB probe_serial."""
    serial = load_board(board_path).probe_serial
    for probe in discover_probes(host, runner).probes:
        if probe.probe_serial == serial and probe.device:
            return probe.device
    raise ProbeError(f"no UART tty device found for probe '{serial}' on host '{host}'")


def _parse_core_telemetry(openocd_output: str) -> tuple[str, int, int]:
    cortex_match = CORTEX_CORE_PATTERN.search(openocd_output)
    if cortex_match is not None:
        core = "cortex-m0plus" if cortex_match.group(1) == "Cortex-M0+" else "cortex-m33"
        return core, int(cortex_match.group(2)), int(cortex_match.group(3))
    riscv_match = RISCV_CORE_PATTERN.search(openocd_output)
    tdata1 = read_registers(openocd_output).get("tdata1")
    if riscv_match is not None and tdata1 is not None:
        triggers = int(riscv_match.group(1))
        if triggers < 1 or ((tdata1 >> 28) & 0xF) != 2:
            raise ProbeError("RISC-V trigger module did not report type-2 mcontrol triggers")
        return "riscv32", triggers, triggers
    raise ProbeError("OpenOCD output missing processor core and verified breakpoint telemetry")


def _parse_debug_telemetry(openocd_output: str, spec: FamilySpec) -> tuple[str, int]:
    match = DPIDR_OR_TAP_PATTERN.search(openocd_output)
    if match is None:
        raise ProbeError("OpenOCD output missing SWD DPIDR or JTAG TAP debug_identifier")
    transport = "swd" if match.group(1) == "SWD DPIDR" else "jtag"
    debug_word = int(match.group(2), 16)
    if transport != spec.expected_transport or debug_word != spec.expected_debug_id:
        raise ProbeError(f"debug_identifier 0x{debug_word:08x}/{transport} mismatch")
    return transport, debug_word


def _check_chip_identifier(spec: FamilySpec, chip_word: int) -> None:
    if chip_word == 0:
        raise ProbeError(
            f"chip_identifier register at 0x{spec.chip_register_address:08x} returned 0x00000000"
        )
    rp_parts = {"rp2040": 2, "rp2350": 4}
    if spec.family in rp_parts:
        if (chip_word & 0xFFF) != 0x927 or ((chip_word >> 12) & 0xFFFF) != rp_parts[spec.family]:
            raise ProbeError(f"{spec.family} SYSINFO_CHIP_ID mismatch: 0x{chip_word:08x}")
    elif ((chip_word >> 18) & 0x3F) == 0:
        raise ProbeError(f"ESP32-C6 EFUSE wafer version register invalid: 0x{chip_word:08x}")


def _parse_rp_pin_count(openocd_output: str, spec: FamilySpec) -> int:
    if spec.family == "rp2040":
        pads = read_ints(openocd_output, spec.gpio_probe_address, 34)
        if pads[33] != RP_PADS_BLOCK_FOOTER or not all((w & 0xFF) != 0 for w in pads[1:31]):
            raise ProbeError("RP2040 PADS_BANK0 block failed silicon pad verification")
        return len(pads[1:31])
    pkg_sel = read_ints(openocd_output, spec.chip_register_address + 4, 1)[0] & 1
    pads = read_ints(openocd_output, spec.gpio_probe_address, 52)
    if pads[51] != RP_PADS_BLOCK_FOOTER:
        raise ProbeError("RP2350 PADS_BANK0 block missing silicon footer")
    populated = [w for w in pads[1:49] if (w & 0xFF) != 0]
    unpopulated = [w for w in pads[1:49] if w == 0]
    if len(populated) + len(unpopulated) != 48 or bool(unpopulated) != bool(pkg_sel):
        raise ProbeError("RP2350 PADS_BANK0 pad registers conflict with SYSINFO_PACKAGE_SEL")
    return len(populated) - pkg_sel


def _parse_verified_pin_count(openocd_output: str, spec: FamilySpec) -> int:
    if spec.machine != EM_RISCV:
        return _parse_rp_pin_count(openocd_output, spec)
    pads = read_ints(openocd_output, spec.gpio_probe_address, 32)
    date_word = read_ints(openocd_output, spec.gpio_probe_address + 0xFC, 1)[0]
    unmapped = read_ints(openocd_output, spec.gpio_probe_address + 0x80, 1)[0]
    if date_word != ESP32C6_IOMUX_DATE_WORD or unmapped != date_word:
        raise ProbeError("ESP32-C6 IO_MUX peripheral failed boundary verification")
    if not all(0 < w <= 0xFFFF for w in pads[1:32]):
        raise ProbeError("ESP32-C6 IO_MUX pad registers failed validation")
    return len(pads[1:32])


def _parse_verified_pulls(openocd_output: str, spec: FamilySpec) -> tuple[bool, bool]:
    pad0_addr, (up_mask, down_mask) = spec.gpio_probe_address + 4, spec.pull_masks
    history = collect_memory_history(openocd_output).get(pad0_addr, [])
    if len(history) < 3:
        raise ProbeError(f"OpenOCD output missing active pull probe readouts at 0x{pad0_addr:08x}")
    both = up_mask | down_mask
    return (history[-2] & both) == up_mask, (history[-1] & both) == down_mask


def _build_rp_extract_head(spec: FamilySpec, rst_addr: int, rst_mask: int) -> tuple[str, ...]:
    chip_words = 2 if spec.family == "rp2350" else 1
    pad_words = 52 if spec.family == "rp2350" else 34
    return (
        f"set r0 [read_memory 0x{rst_addr:08x} 32 1]",
        f"mww 0x{rst_addr + RP_ATOMIC_CLEAR_OFFSET:08x} 0x{rst_mask:x}",
        f"mdw 0x{spec.chip_register_address:08x} {chip_words}",
        f"mdw 0x{spec.sram_probe_address:08x} 1",
        f"mdw 0x{spec.gpio_probe_address:08x} {pad_words}",
    )


def _build_extract_actions(spec: FamilySpec) -> tuple[str, ...]:
    pad0, (up_mask, down_mask) = spec.gpio_probe_address + 4, spec.pull_masks
    both, gpio_b, chip_b = up_mask | down_mask, spec.gpio_probe_address, spec.chip_register_address
    if spec.machine == EM_RISCV or spec.reset_pads_target is None:
        head = (
            "riscv info",
            "reg tdata1",
            f"mdw 0x{chip_b:08x} 1",
            f"mdw 0x{spec.sram_probe_address:08x} 1",
            f"mdw 0x{gpio_b:08x} 32",
            f"mdw 0x{gpio_b + 0xFC:08x} 1",
            f"mdw 0x{gpio_b + 0x80:08x} 1",
        )
        restore: tuple[str, ...] = ()
    else:
        rst_addr, rst_mask = spec.reset_pads_target
        head = _build_rp_extract_head(spec, rst_addr, rst_mask)
        restore = (f"mww 0x{rst_addr + 0x2000:08x} [expr {{$r0 & 0x{rst_mask:x}}}]",)
    read_pad0 = f"mdw 0x{pad0:08x} 1"
    tail = (
        f"set p0 [read_memory 0x{pad0:08x} 32 1]",
        f"mww 0x{pad0:08x} [expr {{($p0 & ~0x{both:x}) | 0x{up_mask:x}}}]",
        read_pad0,
        f"mww 0x{pad0:08x} [expr {{($p0 & ~0x{both:x}) | 0x{down_mask:x}}}]",
        read_pad0,
        f"mww 0x{pad0:08x} $p0",
    )
    return (*head, *tail, *restore)


def extract_capability_profile(
    board_path: Path, host: str, runner: CommandRunner = run_ssh_command
) -> CapabilityProfile:
    """Interrogate real silicon via OpenOCD over SSH and return a verified CapabilityProfile."""
    board = load_board(board_path)
    spec = FAMILY_SPECS[board.family]
    output = run_openocd(spec, board.probe_serial, host, _build_extract_actions(spec), runner)
    transport, debug_id = _parse_debug_telemetry(output, spec)
    core, breakpoints, watchpoints = _parse_core_telemetry(output)
    chip_word = read_ints(output, spec.chip_register_address, 1)[0]
    _check_chip_identifier(spec, chip_word)
    read_ints(output, spec.sram_probe_address, 1)
    pin_count = _parse_verified_pin_count(output, spec)
    pull_up, pull_down = _parse_verified_pulls(output, spec)
    head = (resolve_execution_source(runner), host.strip(), board.probe_serial, spec.family)
    dbg = (core, chip_word, debug_id, transport, breakpoints, watchpoints)
    mem = (spec.sram_probe_address, spec.gpio_probe_address, pin_count, pull_up, pull_down)
    return CapabilityProfile(*head, *dbg, *mem)


def _resolve_read_address(
    read_address: int | None, image_path: Path | None, symbol: str | None
) -> int:
    if (symbol is None) != (image_path is None) or (symbol is None) == (read_address is None):
        raise ValueError("provide either --read-address or both --image and --symbol")
    if symbol is not None and image_path is not None:
        read_address = parse_elf_symbol(image_path.read_bytes(), symbol, expected_size=None)
    if read_address is None or not 0 <= read_address <= 0xFFFFFFFF or (read_address % 4) != 0:
        raise ValueError("'read_address' must be a 4-byte aligned 32-bit address")
    return read_address


def debug_target(
    board_path: Path,
    host: str,
    read_address: int | None = None,
    word_count: int = 1,
    runner: CommandRunner = run_ssh_command,
    *,
    image_path: Path | None = None,
    symbol: str | None = None,
) -> DebugSnapshot:
    """Halt target, read CPU/fault registers and memory words via OpenOCD, and resume target."""
    address = _resolve_read_address(read_address, image_path, symbol)
    if word_count < 1 or word_count > 64:
        raise ValueError("'word_count' must be in 1..64")
    board = load_board(board_path)
    spec = FAMILY_SPECS[board.family]
    extra_regs = ("reg ra", "reg mcause") if spec.machine == EM_RISCV else ("reg lr", "reg 16")
    actions = ("reg pc", "reg sp", *extra_regs, f"mdw 0x{address:08x} {word_count}")
    output = run_openocd(spec, board.probe_serial, host, actions, runner)
    registers = read_registers(output)
    if "pc" not in registers or "sp" not in registers:
        raise ProbeError("OpenOCD output missing pc or sp register readout")
    words = parse_memory_words(output, address, word_count)
    lr = registers.get("ra" if spec.machine == EM_RISCV else "lr")
    status = registers.get("mcause" if spec.machine == EM_RISCV else "xpsr")
    head = (resolve_execution_source(runner), host.strip(), board.probe_serial, spec.family)
    return DebugSnapshot(*head, registers["pc"], registers["sp"], words, lr, status)


def check_tick_rate(
    board_path: Path,
    host: str,
    read_address: int,
    *,
    seconds: float = 5.0,
    tolerance: float = 0.1,
    runner: CommandRunner = run_ssh_command,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[float, str | None]:
    """Read a 32-bit tick counter word twice over OpenOCD and check wall-clock rate."""
    if seconds <= 0.0 or tolerance <= 0.0:
        raise ValueError("'seconds' and 'tolerance' must be > 0")
    first_start = clock()
    first = debug_target(board_path, host, read_address, 1, runner)
    first_end = clock()
    sleep(seconds)
    second_start = clock()
    second = debug_target(board_path, host, read_address, 1, runner)
    second_end = clock()
    elapsed = (second_start + second_end) / 2.0 - (first_start + first_end) / 2.0
    if elapsed <= 0.0:
        raise ValueError("wall clock did not advance between samples")
    ticks = (second.memory_words[0].word - first.memory_words[0].word) % (1 << 32)
    rate = ticks / (elapsed * 1000.0)
    if abs(rate - 1.0) > tolerance:
        return rate, f"tick runs at {rate:.2f}x wall clock, allowed 1 +/- {tolerance}"
    return rate, None
