"""Unit tests for domain models, silicon family specs, provenance, and board wiring rules."""

from __future__ import annotations

import pytest

from embedded_control.model import (
    FAMILY_SPECS,
    MOCKUP_SOURCE,
    REAL_HARDWARE_SOURCE,
    Board,
    CapabilityProfile,
    PlannedSignal,
    PlannedTask,
    ProvenanceError,
    check_wiring,
    require_real_hardware,
    resolve_region,
)


def _sample_profile(
    execution_source: str = REAL_HARDWARE_SOURCE,
    family: str = "rp2040",
    pin_count: int = 30,
    pull_up: bool = True,
    pull_down: bool = True,
) -> CapabilityProfile:
    meta = (execution_source, "lab-host-01", "PROBE00000000002", family)
    dbg = ("cortex-m0plus", 0x10002927, 0x0BC12477, "swd", 4, 2)
    return CapabilityProfile(*meta, *dbg, 0x20000000, 0x4001C000, pin_count, pull_up, pull_down)


def test_family_specs_define_valid_usb_ids_and_regions() -> None:
    for family, spec in FAMILY_SPECS.items():
        assert spec.family == family
        assert ":" in spec.vendor_product
        assert not hasattr(spec, "pin_count")
        sram = resolve_region(spec, "sram")
        assert sram.end == sram.start + sram.size
    flash_rp2040 = resolve_region(FAMILY_SPECS["rp2040"], "flash")
    assert flash_rp2040.start == 0x10000000
    with pytest.raises(ValueError, match="does not support flash"):
        resolve_region(FAMILY_SPECS["esp32c6"], "flash")


def test_require_real_hardware_enforces_provenance() -> None:
    require_real_hardware(_sample_profile(execution_source=REAL_HARDWARE_SOURCE))
    with pytest.raises(ProvenanceError, match="REAL_HARDWARE"):
        require_real_hardware(_sample_profile(execution_source=MOCKUP_SOURCE))


def test_check_wiring_accepts_valid_board_and_detects_violations() -> None:
    valid_board = Board(
        "pico",
        "rp2040",
        "PROBE00000000002",
        (
            PlannedSignal("LED_STATUS", 25, "out", "high", "none"),
            PlannedSignal("BUTTON_USER", 15, "in", "low", "up"),
        ),
        (PlannedTask("heartbeat", 500, 0),),
    )
    assert check_wiring(_sample_profile(), valid_board) == []

    restricted = _sample_profile(
        execution_source=MOCKUP_SOURCE,
        family="rp2350",
        pin_count=20,
        pull_up=False,
        pull_down=False,
    )
    bad_board = Board(
        "p",
        "rp2040",
        "S1",
        (
            PlannedSignal("LED_A", 25, "out", "high", "up"),
            PlannedSignal("LED_A", 25, "in", "low", "down"),
        ),
        (
            PlannedTask("hb", 100, 0),
            PlannedTask("hb", 100, 0),
        ),
    )
    violations = check_wiring(restricted, bad_board)
    for expected in ("family", "pin 25", "none", "up", "down", "LED_A", "duplicate pin", "hb"):
        assert any(expected in v for v in violations)
    _check_variant_wiring_rules()


def _check_variant_wiring_rules() -> None:
    rp2040_prof = _sample_profile(family="rp2040", pin_count=30)
    rp2350_prof = _sample_profile(family="rp2350", pin_count=30)
    pico_ok = Board(
        "pico",
        "rp2040",
        "PROBE00000000002",
        (PlannedSignal("LED_STATUS", 25, "out", "high", "none"),),
        (PlannedTask("heartbeat", 500, 0),),
        "pico",
    )
    assert check_wiring(rp2040_prof, pico_ok) == []

    for reserved_pin in (23, 24, 29):
        pico_bad = Board(
            "pico",
            "rp2040",
            "PROBE00000000002",
            (PlannedSignal("INTERNAL_PIN", reserved_pin, "in", "high", "none"),),
            (PlannedTask("heartbeat", 500, 0),),
            "pico",
        )
        assert check_wiring(rp2040_prof, pico_bad) == [
            f"signals[0] (INTERNAL_PIN): pin {reserved_pin} is reserved on board variant 'pico'"
        ]

    for reserved_pin in (23, 24, 25, 29):
        pico2w_bad = Board(
            "pico2w",
            "rp2350",
            "PROBE00000000001",
            (PlannedSignal("LED_STATUS", reserved_pin, "out", "high", "none"),),
            (PlannedTask("heartbeat", 500, 0),),
            "pico2_w",
        )
        assert check_wiring(rp2350_prof, pico2w_bad) == [
            f"signals[0] (LED_STATUS): pin {reserved_pin} is reserved on board variant 'pico2_w'"
        ]

    wrong_family = Board("mismatch", "rp2040", "S1", (), (), "pico2_w")
    assert check_wiring(rp2040_prof, wrong_family) == [
        "board (mismatch): variant 'pico2_w' requires 'rp2350'"
    ]
