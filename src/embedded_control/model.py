"""Domain models, silicon family specifications, ELF32 symbol lookup, and wiring rules."""

from __future__ import annotations

import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

REAL_HARDWARE_SOURCE = "REAL_HARDWARE"
MOCKUP_SOURCE = "MOCKUP"
VALID_SOURCES = frozenset({REAL_HARDWARE_SOURCE, MOCKUP_SOURCE})
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]*$")
DEVICE_PATTERN = re.compile(r"^/dev/tty[A-Za-z0-9._-]+$")

EM_ARM = 40
EM_RISCV = 243
ELF_HEADER = struct.Struct("<16sHHIIIIIHHHHHH")
PROGRAM_HEADER = struct.Struct("<IIIIIIII")
SECTION_HEADER = struct.Struct("<IIIIIIIIII")
SYMBOL_ENTRY = struct.Struct("<IIIBBH")
PT_LOAD, ET_EXEC, SHT_SYMTAB = 1, 2, 2
DLT_RINGBUFFER_BYTES = 1452
DLT_RPC_RESPONSE_ID = 0x03FF


class ProbeError(RuntimeError):
    """Raised when SSH transport, USB discovery, OpenOCD, or serial execution fails."""


class ProvenanceError(ValueError):
    """Raised when provenance is missing, spoofed, or MOCKUP where REAL_HARDWARE is required."""


class ImageError(ValueError):
    """Raised when an image file cannot be parsed as a loadable ELF32 executable."""


class VerifyError(ProbeError):
    """Raised when OpenOCD does not confirm that the written image matches."""


class ProtocolError(ValueError):
    """Raised when a DLT packet, UART stream, or SRAM ringbuffer is malformed."""


@dataclass(frozen=True, slots=True)
class Region:
    """Contiguous target memory region (flash or SRAM)."""

    start: int
    size: int

    @property
    def end(self) -> int:
        return self.start + self.size


@dataclass(frozen=True, slots=True)
class FamilySpec:
    """Deterministic OpenOCD, register probe, and memory specification for a silicon family."""

    family: str
    vendor_product: str
    machine: int
    openocd_command: str
    expected_transport: str
    expected_debug_id: int
    chip_register_address: int
    sram_probe_address: int
    gpio_probe_address: int
    pull_masks: tuple[int, int]
    regions: Mapping[str, Region]
    watchdog_clear: int | None = None
    reset_pads_target: tuple[int, int] | None = None


RP_ADAPTER = "-f interface/cmsis-dap.cfg -c 'transport select swd' -c 'set USE_CORE 0'"
FAMILY_SPECS: dict[str, FamilySpec] = {
    "rp2040": FamilySpec(
        "rp2040",
        "2e8a:000c",
        EM_ARM,
        f"openocd {RP_ADAPTER} -c 'adapter speed 5000' -f target/rp2040.cfg",
        "swd",
        0x0BC12477,
        0x40000000,
        0x20000000,
        0x4001C000,
        (0x08, 0x04),
        {"flash": Region(0x10000000, 0x200000), "sram": Region(0x20000000, 0x42000)},
        0x4005B000,
        (0x4000C000, 0x100),
    ),
    "rp2350": FamilySpec(
        "rp2350",
        "2e8a:000c",
        EM_ARM,
        f"openocd-rpi {RP_ADAPTER} -f target/rp2350.cfg -c 'adapter speed 5000'",
        "swd",
        0x4C013477,
        0x40000000,
        0x20000000,
        0x40038000,
        (0x08, 0x04),
        {"flash": Region(0x10000000, 0x400000), "sram": Region(0x20000000, 0x82000)},
        0x400DB000,
        (0x40020000, 0x200),
    ),
    "esp32c6": FamilySpec(
        "esp32c6",
        "303a:1001",
        EM_RISCV,
        "openocd-esp32 -f board/esp32c6-builtin.cfg",
        "jtag",
        0x0000DC25,
        0x600B0850,
        0x40800000,
        0x60090000,
        (0x100, 0x80),
        {"sram": Region(0x40800000, 0x80000)},
    ),
}


@dataclass(frozen=True, slots=True)
class DiscoveredProbe:
    vendor_product: str
    probe_serial: str
    product_name: str


@dataclass(frozen=True, slots=True)
class DiscoveryReport:
    execution_source: str
    host: str
    probes: tuple[DiscoveredProbe, ...]


@dataclass(frozen=True, slots=True)
class CapabilityProfile:
    execution_source: str
    host: str
    probe_serial: str
    family: str
    core: str
    chip_identifier: str
    debug_identifier: str
    transport: str
    breakpoints: int
    watchpoints: int
    sram_probe_address: str
    gpio_probe_address: str
    pin_count: int
    supports_pull_up: bool
    supports_pull_down: bool


@dataclass(frozen=True, slots=True)
class MemoryWord:
    address: str
    word: str


@dataclass(frozen=True, slots=True)
class DebugSnapshot:
    execution_source: str
    host: str
    probe_serial: str
    family: str
    program_counter: str
    stack_pointer: str
    memory_words: tuple[MemoryWord, ...]


@dataclass(frozen=True, slots=True)
class PlannedSignal:
    name: str
    pin: int
    direction: str
    active: str
    pull: str


@dataclass(frozen=True, slots=True)
class PlannedTask:
    name: str
    period_ms: int
    offset_ms: int


@dataclass(frozen=True, slots=True)
class Board:
    name: str
    family: str
    probe_serial: str
    signals: tuple[PlannedSignal, ...] = ()
    tasks: tuple[PlannedTask, ...] = ()


@dataclass(frozen=True, slots=True)
class DltPacket:
    counter: int
    timestamp_ms: int
    severity: str
    ecu_id: str
    app_id: str
    context_id: str
    message_id: int
    arguments: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class RingbufferState:
    write_count: int
    overwrite_count: int
    capacity: int
    head: int
    tail: int
    count: int
    packets: tuple[DltPacket, ...]


@dataclass(frozen=True, slots=True)
class TraceReport:
    execution_source: str
    host: str
    transport: str
    ringbuffer: RingbufferState | None
    packets: tuple[DltPacket, ...]


@dataclass(frozen=True, slots=True)
class RpcReport:
    execution_source: str
    host: str
    transport: str
    service_id: int
    response_id: int
    status: int
    detail: int


def require_real_hardware(profile: CapabilityProfile) -> None:
    """Reject any profile not extracted from REAL_HARDWARE."""
    if profile.execution_source != REAL_HARDWARE_SOURCE:
        raise ProvenanceError(
            f"profile execution_source is '{profile.execution_source}'; "
            f"'{REAL_HARDWARE_SOURCE}' is required"
        )


def resolve_region(spec: FamilySpec, memory: str) -> Region:
    """Return the family region for memory, failing for unsupported combinations."""
    if memory not in spec.regions:
        raise ValueError(f"{spec.family} does not support {memory} loads")
    return spec.regions[memory]


def _check_signal(index: int, signal: PlannedSignal, prof: CapabilityProfile) -> list[str]:
    max_pin = prof.pin_count - 1
    rules = (
        (not 0 <= signal.pin <= max_pin, f"pin {signal.pin} out of range 0..{max_pin}"),
        (
            signal.direction == "out" and signal.pull != "none",
            "output signal must use pull = 'none'",
        ),
        (signal.pull == "up" and not prof.supports_pull_up, "target does not support pull = 'up'"),
        (
            signal.pull == "down" and not prof.supports_pull_down,
            "target does not support pull = 'down'",
        ),
    )
    return [f"signals[{index}] ({signal.name}): {msg}" for failed, msg in rules if failed]


def _check_duplicates(section: str, label: str, entries: Sequence[object]) -> list[str]:
    seen: set[object] = set()
    violations: list[str] = []
    for index, entry in enumerate(entries):
        if entry in seen:
            violations.append(f"{section}[{index}]: duplicate {label} {entry!r}")
        seen.add(entry)
    return violations


def check_wiring(profile: CapabilityProfile, board: Board) -> list[str]:
    """Return capability violations for planned board, signals, and tasks against profile."""
    mismatch = f"board ({board.name}): family '{board.family}' != '{profile.family}'"
    return [
        *([mismatch] if board.family and board.family != profile.family else []),
        *(v for index, s in enumerate(board.signals) for v in _check_signal(index, s, profile)),
        *_check_duplicates("signals", "name", [s.name for s in board.signals]),
        *_check_duplicates("signals", "pin", [s.pin for s in board.signals]),
        *_check_duplicates("tasks", "name", [t.name for t in board.tasks]),
    ]
