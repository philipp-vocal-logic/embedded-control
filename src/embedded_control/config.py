"""Strict TOML parsing and deterministic TOML formatting for embedded-control."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Collection
from pathlib import Path
from typing import Any

from embedded_control.model import (
    DLT_RPC_RESPONSE_ID,
    FAMILY_SPECS,
    TOKEN_PATTERN,
    VALID_SOURCES,
    VARIANT_FAMILIES,
    Board,
    CapabilityProfile,
    DebugSnapshot,
    DiscoveryReport,
    DltPacket,
    PlannedSignal,
    PlannedTask,
    ProvenanceError,
    RpcReport,
    TraceReport,
    validate_token,
)

SIGNAL_NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")
TASK_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
HEX_WORD_PATTERN = re.compile(r"^0x[0-9a-f]{8}$")

PROFILE_KEYS: dict[str, set[str]] = {
    "provenance": {"execution_source", "host", "probe_serial"},
    "target": {"family", "core", "chip_identifier", "debug_identifier"},
    "debug": {"transport", "breakpoints", "watchpoints"},
    "memory": {"sram_probe_address", "gpio_probe_address"},
    "gpio": {"pin_count", "supports_pull_up", "supports_pull_down"},
}
BOARD_ROOT_KEYS = {"board", "signals", "tasks"}
BOARD_KEYS = {"name", "family", "probe_serial", "variant"}
SIGNAL_KEYS = {"name", "pin", "dir", "active", "pull"}
TASK_KEYS = {"name", "period_ms", "offset_ms"}


def default_profile_path(family: str) -> Path:
    """Return the repository capability profile path for a silicon family."""
    return Path(__file__).resolve().parent.parent.parent / "profiles" / f"{family}.toml"


def _require_table(
    raw: Any, scope: str, allowed: Collection[str], opt: Collection[str] = ()
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"'{scope}' must be a table")
    if unknown := sorted(set(raw) - set(allowed)):
        raise ValueError(f"unknown keys in {scope}: {unknown}")
    if missing := sorted((set(allowed) - set(opt)) - set(raw)):
        raise ValueError(f"missing keys in {scope}: {missing}")
    return raw


def _require_string(table: dict[str, Any], key: str, scope: str) -> str:
    entry = table.get(key)
    if not isinstance(entry, str) or not entry.strip():
        raise ValueError(f"'{scope}.{key}' must be a non-empty string")
    return entry.strip()


def _require_pattern(table: dict[str, Any], key: str, scope: str, pattern: re.Pattern[str]) -> str:
    return validate_token(f"{scope}.{key}", _require_string(table, key, scope), pattern)


def _require_int(table: dict[str, Any], key: str, scope: str, minimum: int = 0) -> int:
    entry = table.get(key)
    if not isinstance(entry, int) or isinstance(entry, bool) or entry < minimum:
        raise ValueError(f"'{scope}.{key}' must be an integer >= {minimum}")
    return entry


def _require_bool(table: dict[str, Any], key: str, scope: str) -> bool:
    entry = table.get(key)
    if not isinstance(entry, bool):
        raise ValueError(f"'{scope}.{key}' must be a boolean")
    return entry


def _require_hex_word(table: dict[str, Any], key: str, scope: str, non_zero: bool = False) -> int:
    word = _require_string(table, key, scope).lower()
    if HEX_WORD_PATTERN.match(word) is None:
        raise ValueError(f"'{scope}.{key}' must be an 8-digit lowercase hex word: '{word}'")
    parsed = int(word, 16)
    if non_zero and parsed == 0:
        raise ValueError(f"'{scope}.{key}' must not be 0x00000000")
    return parsed


def _require_choice(
    table: dict[str, Any], key: str, scope: str, choices: Collection[str], default: str = ""
) -> str:
    word = default if default and key not in table else _require_string(table, key, scope)
    if word not in choices:
        raise ValueError(f"'{scope}.{key}' must be one of {sorted(choices)}: '{word}'")
    return word


def parse_capability_profile(text: str) -> CapabilityProfile:
    """Parse and strictly validate a capability.toml document."""
    raw = _require_table(tomllib.loads(text), "capability.toml", PROFILE_KEYS)
    prov, target, debug, memory, gpio = (
        _require_table(raw[section], section, keys) for section, keys in PROFILE_KEYS.items()
    )
    source = _require_string(prov, "execution_source", "provenance")
    if source not in VALID_SOURCES:
        raise ProvenanceError(
            f"provenance.execution_source must be one of {sorted(VALID_SOURCES)}: '{source}'"
        )
    return CapabilityProfile(
        source,
        _require_pattern(prov, "host", "provenance", TOKEN_PATTERN),
        _require_pattern(prov, "probe_serial", "provenance", TOKEN_PATTERN),
        _require_choice(target, "family", "target", FAMILY_SPECS),
        _require_string(target, "core", "target"),
        _require_hex_word(target, "chip_identifier", "target", non_zero=True),
        _require_hex_word(target, "debug_identifier", "target", non_zero=True),
        _require_choice(debug, "transport", "debug", ("swd", "jtag")),
        _require_int(debug, "breakpoints", "debug", minimum=1),
        _require_int(debug, "watchpoints", "debug", minimum=1),
        _require_hex_word(memory, "sram_probe_address", "memory"),
        _require_hex_word(memory, "gpio_probe_address", "memory"),
        _require_int(gpio, "pin_count", "gpio", minimum=1),
        _require_bool(gpio, "supports_pull_up", "gpio"),
        _require_bool(gpio, "supports_pull_down", "gpio"),
    )


def load_capability_profile(path: Path) -> CapabilityProfile:
    """Load and validate a capability.toml file from disk."""
    return parse_capability_profile(path.read_text(encoding="utf-8"))


def _parse_signal_entry(index: int, raw_entry: Any) -> PlannedSignal:
    scope = f"signals[{index}]"
    entry = _require_table(raw_entry, scope, SIGNAL_KEYS, ("pull",))
    return PlannedSignal(
        _require_pattern(entry, "name", scope, SIGNAL_NAME_PATTERN),
        _require_int(entry, "pin", scope, minimum=0),
        _require_choice(entry, "dir", scope, ("in", "out")),
        _require_choice(entry, "active", scope, ("high", "low")),
        _require_choice(entry, "pull", scope, ("none", "up", "down"), default="none"),
    )


def _parse_task_entry(index: int, raw_entry: Any) -> PlannedTask:
    scope = f"tasks[{index}]"
    entry = _require_table(raw_entry, scope, TASK_KEYS)
    name = _require_pattern(entry, "name", scope, TASK_NAME_PATTERN)
    period_ms = _require_int(entry, "period_ms", scope, minimum=1)
    offset_ms = _require_int(entry, "offset_ms", scope, minimum=0)
    if offset_ms >= period_ms:
        raise ValueError(f"'{scope}.offset_ms' ({offset_ms}) must be < period_ms ({period_ms})")
    return PlannedTask(name, period_ms, offset_ms)


def _parse_optional_list(raw: dict[str, Any], key: str, require_wiring: bool) -> list[Any]:
    if key not in raw and not require_wiring:
        return []
    entries = raw.get(key)
    if not isinstance(entries, list) or not entries:
        raise ValueError(f"'{key}' must be a non-empty list of tables")
    return entries


def parse_board(text: str, *, require_wiring: bool = False) -> Board:
    """Parse and validate a board/wiring TOML document."""
    opt_root = () if require_wiring else ("signals", "tasks")
    raw = _require_table(tomllib.loads(text), "board.toml", BOARD_ROOT_KEYS, opt_root)
    board = _require_table(raw["board"], "board", BOARD_KEYS, ("name", "variant"))
    family = _require_choice(board, "family", "board", FAMILY_SPECS)
    serial = _require_pattern(board, "probe_serial", "board", TOKEN_PATTERN)
    name = _require_string(board, "name", "board") if "name" in board else serial
    variant = (
        _require_choice(board, "variant", "board", VARIANT_FAMILIES) if "variant" in board else ""
    )
    raw_signals = _parse_optional_list(raw, "signals", require_wiring)
    raw_tasks = _parse_optional_list(raw, "tasks", require_wiring)
    signals = tuple(_parse_signal_entry(index, s) for index, s in enumerate(raw_signals))
    tasks = tuple(_parse_task_entry(index, t) for index, t in enumerate(raw_tasks))
    return Board(name, family, serial, signals, tasks, variant)


def load_board(path: Path, *, require_wiring: bool = False) -> Board:
    """Load and validate a board TOML file from disk."""
    return parse_board(path.read_text(encoding="utf-8"), require_wiring=require_wiring)


def _format_provenance(execution_source: str, host: str, **extra: str) -> str:
    lines = ["[provenance]", f'execution_source = "{execution_source}"', f'host = "{host}"']
    lines.extend(f'{key} = "{word}"' for key, word in extra.items())
    return "\n".join(lines) + "\n"


def format_discovery_report(report: DiscoveryReport) -> str:
    """Serialize a DiscoveryReport into deterministic TOML with explicit provenance."""
    head = _format_provenance(report.execution_source, report.host)
    return head + "".join(
        f'\n[[probes]]\nvendor_product = "{p.vendor_product}"\n'
        f'probe_serial = "{p.probe_serial}"\nproduct_name = "{p.product_name}"\n'
        + (f'device = "{p.device}"\n' if p.device else "")
        for p in report.probes
    )


def format_capability_profile(profile: CapabilityProfile) -> str:
    """Serialize a CapabilityProfile into deterministic TOML with explicit provenance."""
    prov = _format_provenance(
        profile.execution_source, profile.host, probe_serial=profile.probe_serial
    )
    pull_up = "true" if profile.supports_pull_up else "false"
    pull_down = "true" if profile.supports_pull_down else "false"
    return (
        f"{prov}\n"
        f'[target]\nfamily = "{profile.family}"\ncore = "{profile.core}"\n'
        f'chip_identifier = "0x{profile.chip_identifier:08x}"\n'
        f'debug_identifier = "0x{profile.debug_identifier:08x}"\n\n'
        f'[debug]\ntransport = "{profile.transport}"\n'
        f"breakpoints = {profile.breakpoints}\nwatchpoints = {profile.watchpoints}\n\n"
        f'[memory]\nsram_probe_address = "0x{profile.sram_probe_address:08x}"\n'
        f'gpio_probe_address = "0x{profile.gpio_probe_address:08x}"\n\n'
        f"[gpio]\npin_count = {profile.pin_count}\nsupports_pull_up = {pull_up}\n"
        f"supports_pull_down = {pull_down}\n"
    )


def format_debug_snapshot(snap: DebugSnapshot) -> str:
    """Serialize a DebugSnapshot into deterministic TOML with explicit provenance."""
    prov = _format_provenance(
        snap.execution_source, snap.host, probe_serial=snap.probe_serial, family=snap.family
    )
    lr = f'lr = "0x{snap.link_register:08x}"\n' if snap.link_register is not None else ""
    stat = f'status = "0x{snap.status_register:08x}"\n' if snap.status_register is not None else ""
    head = (
        f'{prov}\n[registers]\npc = "0x{snap.program_counter:08x}"\n'
        f'sp = "0x{snap.stack_pointer:08x}"\n{lr}{stat}'
    )
    return head + "".join(
        f'\n[[memory_words]]\naddress = "0x{w.address:08x}"\nword = "0x{w.word:08x}"\n'
        for w in snap.memory_words
    )


def _format_packet(packet: DltPacket) -> str:
    args = ", ".join(str(arg) for arg in packet.arguments)
    return (
        f"\n[[packets]]\ncounter = {packet.counter}\ntimestamp_ms = {packet.timestamp_ms}\n"
        f'severity = "{packet.severity}"\necu_id = "{packet.ecu_id}"\n'
        f'app_id = "{packet.app_id}"\ncontext_id = "{packet.context_id}"\n'
        f'message_id = "0x{packet.message_id:08x}"\narguments = [{args}]\n'
    )


def format_trace_report(report: TraceReport) -> str:
    """Serialize a TraceReport into deterministic TOML with explicit provenance."""
    parts = [_format_provenance(report.execution_source, report.host, transport=report.transport)]
    if report.ringbuffer is not None:
        ring = report.ringbuffer
        parts.append(
            f"\n[ringbuffer]\nwrite_count = {ring.write_count}\n"
            f"overwrite_count = {ring.overwrite_count}\n"
            f"capacity = {ring.capacity}\ncount = {ring.count}\n"
        )
    parts.extend(_format_packet(packet) for packet in report.packets)
    return "".join(parts)


def format_rpc_report(report: RpcReport) -> str:
    """Serialize an RpcReport into deterministic TOML with explicit provenance."""
    prov = _format_provenance(report.execution_source, report.host, transport=report.transport)
    return (
        f"{prov}\n[rpc]\n"
        f'service_id = "0x{report.service_id:08x}"\n'
        f'response_id = "0x{DLT_RPC_RESPONSE_ID:08x}"\n'
        f"status = {report.status}\ndetail = {report.detail}\n"
    )
