"""Domain models, silicon family specifications, ELF32 header validation, and wiring rules."""

from __future__ import annotations

import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

REAL_HARDWARE_SOURCE, MOCKUP_SOURCE = "REAL_HARDWARE", "MOCKUP"
VALID_SOURCES = frozenset({REAL_HARDWARE_SOURCE, MOCKUP_SOURCE})
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]*$")
DEVICE_PATTERN = re.compile(r"^/dev/tty[A-Za-z0-9._-]+$")
EM_ARM, EM_RISCV, PT_LOAD, ET_EXEC, SHT_SYMTAB = 40, 243, 1, 2, 2
ELF_HEADER, SYMBOL_ENTRY = struct.Struct("<16sHHIIIIIHHHHHH"), struct.Struct("<IIIBBH")
PROGRAM_HEADER, SECTION_HEADER = struct.Struct("<IIIIIIII"), struct.Struct("<IIIIIIIIII")
DLT_RINGBUFFER_BYTES, DLT_RPC_RESPONSE_ID = 1452, 0x03FF


class ControlError(Exception):
    error_tag = "ERR_CONFIG"


class ProbeError(ControlError):
    error_tag = "ERR_PROBE"


class ProvenanceError(ControlError):
    error_tag = "ERR_PROVENANCE"


class ImageError(ControlError):
    error_tag = "ERR_IMAGE"


class VerifyError(ControlError):
    error_tag = "ERR_VERIFY"


class ProtocolError(ControlError):
    error_tag = "ERR_PROTOCOL"


@dataclass(frozen=True, slots=True)
class Region:
    start: int
    size: int

    @property
    def end(self) -> int:
        return self.start + self.size


@dataclass(frozen=True, slots=True)
class FamilySpec:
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
RP2040_OPENOCD = f"openocd {RP_ADAPTER} -c 'adapter speed 5000' -f target/rp2040.cfg"
RP2350_OPENOCD = f"openocd-rpi {RP_ADAPTER} -f target/rp2350.cfg -c 'adapter speed 5000'"
RP2040_MEM = {"flash": Region(0x10000000, 0x200000), "sram": Region(0x20000000, 0x42000)}
RP2350_MEM = {"flash": Region(0x10000000, 0x400000), "sram": Region(0x20000000, 0x82000)}
RP2040_SPEC = ("rp2040", "2e8a:000c", EM_ARM, RP2040_OPENOCD, "swd", 0x0BC12477, 0x40000000)
RP2350_SPEC = ("rp2350", "2e8a:000c", EM_ARM, RP2350_OPENOCD, "swd", 0x4C013477, 0x40000000)
ESP32C6_SPEC = ("esp32c6", "303a:1001", EM_RISCV, "openocd-esp32 -f board/esp32c6-builtin.cfg")
RP2040_TAIL = (0x20000000, 0x4001C000, (8, 4), RP2040_MEM, 0x4005B000, (0x4000C000, 0x100))
RP2350_TAIL = (0x20000000, 0x40038000, (8, 4), RP2350_MEM, 0x400DB000, (0x40020000, 0x200200))
ESP32C6_TAIL = ("jtag", 0x0000DC25, 0x600B0850, 0x40800000, 0x60090000, (0x100, 0x80))
FAMILY_SPECS: dict[str, FamilySpec] = {
    "rp2040": FamilySpec(*RP2040_SPEC, *RP2040_TAIL),
    "rp2350": FamilySpec(*RP2350_SPEC, *RP2350_TAIL),
    "esp32c6": FamilySpec(*ESP32C6_SPEC, *ESP32C6_TAIL, {"sram": Region(0x40800000, 0x80000)}),
}
VARIANT_FAMILIES = {"pico": "rp2040", "pico_w": "rp2040", "pico2": "rp2350", "pico2_w": "rp2350"}
VARIANT_RESERVED_PINS: dict[str, tuple[int, ...]] = {
    v: (23, 24, 25, 29) if "_w" in v else (23, 24, 29) for v in VARIANT_FAMILIES
}


@dataclass(frozen=True, slots=True)
class DiscoveredProbe:
    vendor_product: str
    probe_serial: str
    product_name: str
    device: str = ""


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
    chip_identifier: int
    debug_identifier: int
    transport: str
    breakpoints: int
    watchpoints: int
    sram_probe_address: int
    gpio_probe_address: int
    pin_count: int
    supports_pull_up: bool
    supports_pull_down: bool


@dataclass(frozen=True, slots=True)
class MemoryWord:
    address: int
    word: int


@dataclass(frozen=True, slots=True)
class DebugSnapshot:
    execution_source: str
    host: str
    probe_serial: str
    family: str
    program_counter: int
    stack_pointer: int
    memory_words: tuple[MemoryWord, ...]
    link_register: int | None = None
    status_register: int | None = None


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
    variant: str = ""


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
    status: int
    detail: int


def validate_token(label: str, token: str, pattern: re.Pattern[str] = TOKEN_PATTERN) -> str:
    """Ensure host, probe_serial, or device token matches the safe character pattern."""
    cleaned = token.strip()
    if pattern.match(cleaned) is None:
        raise ValueError(f"'{label}' must match {pattern.pattern}: '{token}'")
    return cleaned


def parse_elf_header(raw: bytes) -> tuple[int, ...]:
    """Validate and unpack a 32-bit little-endian ELF header, raising ImageError on failure."""
    if len(raw) < ELF_HEADER.size or raw[:4] != b"\x7fELF":
        raise ImageError("not an ELF file")
    if raw[4:6] != b"\x01\x01":
        raise ImageError("not a 32-bit little-endian ELF")
    return ELF_HEADER.unpack_from(raw)


def _extract_symtab(raw: bytes) -> tuple[bytes, bytes]:
    shoff, *_, shentsize, shnum, _ = parse_elf_header(raw)[6:]
    if shnum == 0 or shentsize != SECTION_HEADER.size or shoff + shnum * shentsize > len(raw):
        raise ImageError("ELF section header table is missing or truncated")
    secs = list(SECTION_HEADER.iter_unpack(raw[shoff : shoff + shnum * shentsize]))
    for _, sh_type, _, _, off, size, link, *_ in secs:
        if sh_type == SHT_SYMTAB and 0 <= link < len(secs):
            return raw[off : off + size], raw[secs[link][4] : secs[link][4] + secs[link][5]]
    raise ImageError("ELF image has no SHT_SYMTAB symbol table")


def parse_elf_symbol(
    raw_elf: bytes, symbol_name: str, expected_size: int | None = DLT_RINGBUFFER_BYTES
) -> int:
    """Return the address of a symbol in a 32-bit little-endian ELF."""
    symtab, strtab = _extract_symtab(raw_elf)
    target, limit = symbol_name.encode("ascii") + b"\x00", len(symtab) - (len(symtab) % 16)
    matches = [
        (addr, size)
        for off, addr, size, *_ in SYMBOL_ENTRY.iter_unpack(symtab[:limit])
        if addr != 0 and strtab[off : off + len(target)] == target
    ]
    if len(matches) != 1 or (expected_size and matches[0][1] not in (0, expected_size)):
        raise ValueError(f"symbol '{symbol_name}' missing, ambiguous, or wrong size")
    return matches[0][0]


def require_real_hardware(profile: CapabilityProfile) -> None:
    """Reject any profile not extracted from REAL_HARDWARE."""
    if (src := profile.execution_source) != REAL_HARDWARE_SOURCE:
        raise ProvenanceError(f"profile execution_source is '{src}'; '{REAL_HARDWARE_SOURCE}' only")


def resolve_region(spec: FamilySpec, memory: str) -> Region:
    """Return the family region for memory, failing for unsupported combinations."""
    if memory not in spec.regions:
        raise ValueError(f"{spec.family} does not support {memory} loads")
    return spec.regions[memory]


def _check_signal(
    index: int, sig: PlannedSignal, prof: CapabilityProfile, variant: str = ""
) -> list[str]:
    max_pin, pull, reserved = prof.pin_count - 1, sig.pull, VARIANT_RESERVED_PINS.get(variant, ())
    rules = (
        (not 0 <= sig.pin <= max_pin, f"pin {sig.pin} out of range 0..{max_pin}"),
        (sig.pin in reserved, f"pin {sig.pin} is reserved on board variant '{variant}'"),
        (sig.direction == "out" and pull != "none", "output signal must use pull = 'none'"),
        (pull == "up" and not prof.supports_pull_up, "target does not support pull = 'up'"),
        (pull == "down" and not prof.supports_pull_down, "target does not support pull = 'down'"),
    )
    return [f"signals[{index}] ({sig.name}): {msg}" for failed, msg in rules if failed]


def _check_duplicates(sec: str, key: str, seq: Sequence[object]) -> list[str]:
    return [f"{sec}[{i}]: duplicate {key} {e!r}" for i, e in enumerate(seq) if seq.index(e) < i]


def check_wiring(prof: CapabilityProfile, board: Board) -> list[str]:
    """Return capability violations for planned board, signals, and tasks against profile."""
    mismatch = f"board ({board.name}): family '{board.family}' != '{prof.family}'"
    expected = VARIANT_FAMILIES.get(board.variant, board.family)
    variant_mismatch = f"board ({board.name}): variant '{board.variant}' requires '{expected}'"
    return [
        *([mismatch] if board.family and board.family != prof.family else []),
        *([variant_mismatch] if board.variant and expected != board.family else []),
        *(v for i, s in enumerate(board.signals) for v in _check_signal(i, s, prof, board.variant)),
        *_check_duplicates("signals", "name", [s.name for s in board.signals]),
        *_check_duplicates("signals", "pin", [s.pin for s in board.signals]),
        *_check_duplicates("tasks", "name", [t.name for t in board.tasks]),
    ]
