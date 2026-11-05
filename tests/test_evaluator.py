"""Unit tests for USB probe discovery, OpenOCD capability extraction, and target debugging."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from embedded_control.evaluator import (
    KNOWN_DEBUG_USB_IDS,
    _build_extract_actions,
    debug_target,
    discover_probes,
    extract_capability_profile,
)
from embedded_control.model import FAMILY_SPECS, MOCKUP_SOURCE, ProbeError

MOCKUP_SYSFS_OUTPUT = (
    b"2e8a:000c\tPROBE00000000001\tDebug Probe (CMSIS-DAP)\n"
    b"303a:1001\t02:00:00:00:00:05\tUSB JTAG/serial debug unit\n"
    b"1d6b:0002\t0000:00:14.0\txHCI Host Controller\n"
)

MOCKUP_RP2040_OPENOCD_OUTPUT = b"""
Info : SWD DPIDR 0x0bc12477, DLPIDR 0x00000001
Info : [rp2040.core0] Cortex-M0+ r0p1 processor detected
Info : [rp2040.core0] target has 4 breakpoints, 2 watchpoints
0x40000000: 10002927
0x20000000: be08833d
0x4001c000: 00000000 00000056 00000056 00000056 00000056 00000056 00000056 00000056
0x4001c020: 00000056 00000056 00000056 00000056 00000056 00000056 00000056 00000056
0x4001c040: 00000056 00000056 00000056 00000056 00000056 00000056 00000056 00000056
0x4001c060: 00000056 00000056 00000056 00000056 00000056 00000056 00000056 000000da
0x4001c080: 0000005a 70616430
0x4001c004: 0000005a
0x4001c004: 00000056
"""

MOCKUP_RP2350_OPENOCD_OUTPUT = b"""
Info : SWD DPIDR 0x4c013477
Info : [rp2350.dap.core0] Cortex-M33 r1p0 processor detected
Info : [rp2350.dap.core0] target has 8 breakpoints, 4 watchpoints
pc (/32): 0x10003384
sp (/32): 0x20081f00
0x40000000: 20004927 00000001
0x20000000: 20082000
0x40038000: 00000000 00000116 00000116 00000116 00000116 00000116 00000116 00000116
0x40038020: 00000116 00000116 00000116 00000116 00000116 00000116 00000116 00000116
0x40038040: 00000116 00000116 00000116 00000116 00000116 00000116 00000116 00000116
0x40038060: 0000005a 00000056 00000056 00000116 00000116 00000116 00000077 00000116
0x40038080: 00000000 00000000 00000000 00000000 00000000 00000000 00000000 00000000
0x400380a0: 00000000 00000000 00000000 00000000 00000000 00000000 00000000 00000000
0x400380c0: 00000000 0000005a 0000005a 70616430
0x40038004: 0000011a
0x40038004: 00000116
"""

MOCKUP_ESP32C6_OPENOCD_OUTPUT = b"""
Info : JTAG tap: esp32c6.tap0 tap/device found: 0x0000dc25 (mfg: 0x612)
Info : [esp32c6] Examined RISC-V core
Info : [esp32c6] Found 4 triggers
tdata1 (/32): 0x23e00000
pc (/32): 0x408035e6
sp (/32): 0x4080f330
0x600b0850: 19080000
0x40800000: 0800006f
0x60090000: 00001def 00000802 00000802 00000a02 00000a02 00000a02 00000a02 00000a02
0x60090020: 00000a02 00001902 00000b02 00000a02 00000a02 00000e02 00000f02 00000a02
0x60090040: 00000a02 00000b02 00000b02 00000a02 00000a02 00000a02 00000a02 00000a02
0x60090060: 00000a02 0000070a 00000702 00001702 00001802 00001702 00000702 00000702
0x600900fc: 02201060
0x60090080: 02201060
0x60090004: 00000902
0x60090004: 00000882
"""


def _make_runner(response: bytes):
    def _runner(argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
        assert argv[0] == "ssh"
        return 0, response

    return _runner


def _write_board(tmp_path: Path, family: str, serial: str) -> Path:
    board = tmp_path / f"{family}.toml"
    board.write_text(f'[board]\nfamily = "{family}"\nprobe_serial = "{serial}"\n', encoding="utf-8")
    return board


def test_discover_probes_filters_supported_usb_debug_units() -> None:
    assert frozenset(spec.vendor_product for spec in FAMILY_SPECS.values()) == KNOWN_DEBUG_USB_IDS
    report = discover_probes("lab-host-01", runner=_make_runner(MOCKUP_SYSFS_OUTPUT))
    assert (report.execution_source, report.host) == (MOCKUP_SOURCE, "lab-host-01")
    assert [p.probe_serial for p in report.probes] == ["PROBE00000000001", "02:00:00:00:00:05"]


def test_discover_probes_fails_fast_when_supported_probes_are_absent() -> None:
    runner = _make_runner(b"1d6b:0002\t0000:00:14.0\txHCI Host Controller\n")
    with pytest.raises(ProbeError, match="no supported USB debug probes"):
        discover_probes("lab-host-01", runner=runner)


def test_extract_capability_profile_verifies_all_three_families(tmp_path: Path) -> None:
    cases = [
        ("rp2040", "PROBE00000000002", MOCKUP_RP2040_OPENOCD_OUTPUT, "cortex-m0plus", 30, 4, 2),
        ("rp2350", "PROBE00000000001", MOCKUP_RP2350_OPENOCD_OUTPUT, "cortex-m33", 30, 8, 4),
        ("esp32c6", "02:00:00:00:00:05", MOCKUP_ESP32C6_OPENOCD_OUTPUT, "riscv32", 31, 4, 4),
    ]
    for family, serial, output, expected_core, pins, bps, wps in cases:
        board = _write_board(tmp_path, family, serial)
        profile = extract_capability_profile(board, "srv", runner=_make_runner(output))
        assert (profile.execution_source, profile.core, profile.pin_count) == (
            MOCKUP_SOURCE,
            expected_core,
            pins,
        )
        assert (profile.breakpoints, profile.watchpoints) == (bps, wps)
        assert profile.supports_pull_up and profile.supports_pull_down
    rp2350_actions = _build_extract_actions(FAMILY_SPECS["rp2350"])
    assert rp2350_actions[:3] == (
        "set r0 [read_memory 0x40020000 32 1]",
        "mww 0x40023000 0x200200",
        "mdw 0x40000000 2",
    )
    assert rp2350_actions[-1] == "mww 0x40022000 [expr {$r0 & 0x200200}]"


@pytest.mark.parametrize(
    ("bad_output", "expected_error"),
    [
        (b"Info : [rp2350.dap.core0] Cortex-M33 r1p0 processor detected\n", "missing SWD DPIDR"),
        (b"Info : SWD DPIDR 0x4c013477\n", "missing processor core"),
        (MOCKUP_RP2350_OPENOCD_OUTPUT.replace(b"0x4c013477", b"0x0bc12477"), "debug_identifier"),
        (MOCKUP_RP2350_OPENOCD_OUTPUT.replace(b"20004927", b"00000000"), "returned 0x00000000"),
        (
            MOCKUP_RP2350_OPENOCD_OUTPUT.replace(b"20004927", b"10002927"),
            "SYSINFO_CHIP_ID mismatch",
        ),
        (MOCKUP_RP2350_OPENOCD_OUTPUT.replace(b"70616430", b"00000000"), "missing silicon footer"),
        (
            MOCKUP_RP2350_OPENOCD_OUTPUT.replace(b"0x40038004: 00000116", b""),
            "missing active pull probe readouts",
        ),
    ],
)
def test_extract_capability_profile_rejects_incomplete_telemetry(
    tmp_path: Path, bad_output: bytes, expected_error: str
) -> None:
    board = _write_board(tmp_path, "rp2350", "PROBE00000000001")
    with pytest.raises(ProbeError, match=expected_error):
        extract_capability_profile(board, "lab-host-01", runner=_make_runner(bad_output))


def test_debug_target_reads_registers_and_memory_and_validates_bounds(tmp_path: Path) -> None:
    board = _write_board(tmp_path, "rp2350", "PROBE00000000001")
    runner = _make_runner(MOCKUP_RP2350_OPENOCD_OUTPUT)
    snap = debug_target(board, "lab-host-01", 0x40000000, 2, runner=runner)
    assert (snap.execution_source, snap.program_counter, snap.stack_pointer) == (
        MOCKUP_SOURCE,
        0x10003384,
        0x20081F00,
    )
    assert [w.word for w in snap.memory_words] == [0x20004927, 0x00000001]

    with pytest.raises(ValueError, match="4-byte aligned"):
        debug_target(board, "lab-host-01", 0x40000002, 1, runner=runner)
    with pytest.raises(ValueError, match="word_count"):
        debug_target(board, "lab-host-01", 0x40000000, 0, runner=runner)
    with pytest.raises(ProbeError, match="missing pc or sp"):
        debug_target(board, "lab-host-01", 0x40000000, 1, runner=_make_runner(b"0x40000000: 0\n"))
