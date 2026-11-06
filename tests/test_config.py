"""Unit tests for strict TOML configuration parsing and deterministic report formatting."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from embedded_control.config import (
    default_profile_path,
    format_capability_profile,
    format_debug_snapshot,
    format_discovery_report,
    format_rpc_report,
    format_trace_report,
    load_board,
    load_capability_profile,
    parse_board,
    parse_capability_profile,
)
from embedded_control.model import (
    FAMILY_SPECS,
    MOCKUP_SOURCE,
    CapabilityProfile,
    DebugSnapshot,
    DiscoveredProbe,
    DiscoveryReport,
    DltPacket,
    MemoryWord,
    ProvenanceError,
    RingbufferState,
    RpcReport,
    TraceReport,
    check_wiring,
    require_real_hardware,
)

VALID_WIRING_TOML = (
    '[board]\nname = "pico"\nfamily = "rp2040"\nprobe_serial = "PROBE00000000002"\n'
    '[[signals]]\nname = "LED_STATUS"\npin = 25\ndir = "out"\nactive = "high"\n'
    '[[signals]]\nname = "BUTTON_USER"\npin = 15\ndir = "in"\nactive = "low"\npull = "up"\n'
    '[[tasks]]\nname = "heartbeat"\nperiod_ms = 500\noffset_ms = 0\n'
)


def _sample_profile(execution_source: str = MOCKUP_SOURCE) -> CapabilityProfile:
    meta = (execution_source, "lab-host-01", "PROBE00000000001", "rp2350")
    dbg = ("cortex-m33", 0x20004927, 0x4C013477, "swd", 8, 4)
    return CapabilityProfile(*meta, *dbg, 0x20000000, 0x40038000, 30, True, True)


def test_capability_profile_roundtrip_and_provenance_validation() -> None:
    profile = _sample_profile(execution_source=MOCKUP_SOURCE)
    rendered = format_capability_profile(profile)
    assert parse_capability_profile(rendered) == profile
    with pytest.raises(ProvenanceError, match="execution_source"):
        parse_capability_profile(rendered.replace('"MOCKUP"', '"SPOOFED"'))


@pytest.mark.parametrize(
    ("mutator", "expected_match"),
    [
        (lambda text: "extra = 1\n" + text, "unknown keys in capability.toml"),
        (lambda text: text + "max_tasks = 8\n", "unknown keys in gpio"),
        (lambda text: text.replace('"0x20004927"', '"0x00000000"'), "must not be 0x00000000"),
        (lambda text: text.replace('"0x20004927"', '"bad_hex"'), "8-digit lowercase hex word"),
        (lambda text: text.replace('"rp2350"', '"stm32"'), "must be one of"),
        (lambda text: text.replace("breakpoints = 8", "breakpoints = 0"), "integer >= 1"),
        (
            lambda text: text.replace("supports_pull_up = true", 'supports_pull_up = "yes"'),
            "boolean",
        ),
        (
            lambda text: 'provenance = "bad"\n[target]\n[debug]\n[memory]\n[gpio]\n',
            "must be a table",
        ),
        (lambda text: text.replace('core = "cortex-m33"\n', ""), "missing keys in target"),
        (lambda text: text.replace('"lab-host-01"', '"-bad-host"'), "provenance\\.host"),
        (
            lambda text: text.replace('"PROBE00000000001"', '"bad;serial"'),
            "provenance\\.probe_serial",
        ),
    ],
)
def test_parse_capability_profile_rejects_invalid_fields(
    mutator: object, expected_match: str
) -> None:
    base_text = format_capability_profile(_sample_profile())
    transform = mutator  # type: ignore[assignment]
    with pytest.raises(ValueError, match=expected_match):
        parse_capability_profile(transform(base_text))


def test_committed_family_profiles_load_as_real_hardware() -> None:
    for family in FAMILY_SPECS:
        profile = load_capability_profile(default_profile_path(family))
        require_real_hardware(profile)
        board_text = VALID_WIRING_TOML.replace("rp2040", family).replace("pin = 25", "pin = 8")
        assert check_wiring(profile, parse_board(board_text, require_wiring=True)) == []
    boards_root = default_profile_path("rp2040").parent.parent / "boards"
    for board_file in sorted(boards_root.glob("*.toml")):
        board = load_board(board_file, require_wiring=True)
        profile = load_capability_profile(default_profile_path(board.family))
        assert check_wiring(profile, board) == []


@pytest.mark.parametrize(
    ("toml_text", "expected_match"),
    [
        ("extra = 1\n" + VALID_WIRING_TOML, "unknown keys in board.toml"),
        (VALID_WIRING_TOML.replace("LED_STATUS", "bad_name"), "signals\\[0\\]\\.name"),
        (VALID_WIRING_TOML.replace('dir = "out"', 'dir = "inout"'), "signals\\[0\\]\\.dir"),
        (VALID_WIRING_TOML.replace("heartbeat", "BadTask"), "tasks\\[0\\]\\.name"),
        (VALID_WIRING_TOML.replace("offset_ms = 0", "offset_ms = 500"), "offset_ms"),
        (VALID_WIRING_TOML.replace("rp2040", "stm32"), "board\\.family"),
        (
            VALID_WIRING_TOML.replace('family = "rp2040"', 'family = "rp2040"\nvariant = "bad"'),
            "board\\.variant",
        ),
        (VALID_WIRING_TOML.replace("PROBE00000000002", "bad;s"), "probe_serial"),
    ],
)
def test_parse_board_rejects_invalid_wiring_schemas(toml_text: str, expected_match: str) -> None:
    with pytest.raises(ValueError, match=expected_match):
        parse_board(toml_text, require_wiring=True)


def test_load_board_requires_family_and_serial_when_wiring_omitted(tmp_path: Path) -> None:
    incomplete = tmp_path / "incomplete.toml"
    incomplete.write_text('[board]\nname = "only_name"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing"):
        load_board(incomplete)


def test_format_discovery_and_debug_reports_emit_deterministic_toml() -> None:
    probe = DiscoveredProbe("2e8a:000c", "PROBE00000000001", "Debug Probe", "/dev/ttyACM0")
    discovery_doc = tomllib.loads(
        format_discovery_report(DiscoveryReport(MOCKUP_SOURCE, "lab-host-01", (probe,)))
    )
    assert discovery_doc["probes"][0]["probe_serial"] == "PROBE00000000001"
    assert discovery_doc["probes"][0]["device"] == "/dev/ttyACM0"

    snapshot = DebugSnapshot(
        MOCKUP_SOURCE,
        "lab-host-01",
        "PROBE00000000001",
        "rp2350",
        0x10003384,
        0x20081F00,
        (MemoryWord(0x40000000, 0x20004927),),
        0x20000A23,
        0xA9000000,
    )
    debug_doc = tomllib.loads(format_debug_snapshot(snapshot))
    assert debug_doc["registers"]["pc"] == "0x10003384"
    assert debug_doc["registers"]["lr"] == "0x20000a23"
    assert debug_doc["registers"]["status"] == "0xa9000000"
    assert debug_doc["memory_words"][0]["word"] == "0x20004927"


def test_format_trace_and_rpc_reports_emit_deterministic_toml() -> None:
    pkt = DltPacket(0, 0, "INFO", "ECU1", "APP1", "STAT", 0x0101, (0,))
    ring = RingbufferState(1, 0, 32, 1, (pkt,))
    trace_doc = tomllib.loads(
        format_trace_report(TraceReport(MOCKUP_SOURCE, "lab-host-01", "sram", ring, (pkt,)))
    )
    assert trace_doc["ringbuffer"]["count"] == 1
    assert trace_doc["packets"][0]["message_id"] == "0x00000101"

    rpc_doc = tomllib.loads(
        format_rpc_report(RpcReport(MOCKUP_SOURCE, "lab-host-01", "sram", 0x0301, 0, 1))
    )
    assert rpc_doc["rpc"]["status"] == 0
