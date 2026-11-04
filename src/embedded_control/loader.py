"""Unified board wiring + ELF32 suitability checks and verified SSH/OpenOCD loading."""

from __future__ import annotations

import re
import struct
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from embedded_control.config import default_profile_path, load_board, load_capability_profile
from embedded_control.model import (
    ELF_HEADER,
    EM_ARM,
    ET_EXEC,
    FAMILY_SPECS,
    PROGRAM_HEADER,
    PT_LOAD,
    Board,
    FamilySpec,
    ImageError,
    ProbeError,
    Region,
    VerifyError,
    check_wiring,
    require_real_hardware,
    resolve_region,
)
from embedded_control.probe import (
    CommandRunner,
    build_openocd_command,
    build_ssh_argv,
    run_ssh_command,
)

WATCHDOG_ENABLE = 0x40000000
ARM_VTOR_ADDRESS = 0xE000ED08
RP2350_IMAGE_DEF_START = struct.pack("<I", 0xFFFFDED3)
RP2350_IMAGE_DEF_END = struct.pack("<I", 0xAB123579)
REMOTE_IMAGE = "image.elf"
STAGE_SCRIPT = f'd=$(mktemp -d) && trap \'rm -rf "$d"\' EXIT && cd "$d" && cat > {REMOTE_IMAGE} && '
VERIFY_FAILURE = re.compile(
    r"verify failed|verification fail|checksum mismatch|^diff \d+ address", re.I | re.M
)
CONFIRMATION = {
    "flash": re.compile(r"\*\* Verified OK \*\*"),
    "sram": re.compile(r"^verified \d+ bytes", re.M),
}


@dataclass(frozen=True, slots=True)
class Segment:
    address: int
    content: bytes

    @property
    def end(self) -> int:
        return self.address + len(self.content)


@dataclass(frozen=True, slots=True)
class Image:
    machine: int
    entry: int
    segments: tuple[Segment, ...]


@dataclass(frozen=True, slots=True)
class StartVector:
    vector_table: int | None
    stack_pointer: int | None
    program_counter: int


@dataclass(frozen=True, slots=True)
class CheckedTarget:
    board: Board
    spec: FamilySpec
    raw: bytes
    image: Image | None
    violations: tuple[str, ...]


def check_crc32_mpeg2(raw: bytes) -> int:
    """Return the non-reflected CRC32/MPEG-2 used by the rp2040 boot2 block."""
    crc = 0xFFFFFFFF
    for byte in raw:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else crc << 1
            crc &= 0xFFFFFFFF
    return crc


def check_rp2040_boot2(head: bytes) -> str | None:
    """Return a violation unless flash starts with a 256-byte boot2 block with valid CRC."""
    if len(head) < 256 or check_crc32_mpeg2(head[:252]) != struct.unpack_from("<I", head, 252)[0]:
        return "rp2040 boot2 block at flash start is missing or has an invalid CRC32"
    return None


def check_rp2350_image_def(head: bytes) -> str | None:
    """Return a violation unless an IMAGE_DEF block lies in the first 4 KiB of flash."""
    start = head.find(RP2350_IMAGE_DEF_START, 0, 4096)
    if start < 0 or start % 4 or head.find(RP2350_IMAGE_DEF_END, start, 4096) < 0:
        return "rp2350 IMAGE_DEF block is missing from the first 4 KiB of flash"
    return None


BOOT_CHECKS: dict[str, Callable[[bytes], str | None]] = {
    "rp2040": check_rp2040_boot2,
    "rp2350": check_rp2350_image_def,
}


def _parse_header(raw: bytes) -> tuple[int, int, int, int]:
    if len(raw) < ELF_HEADER.size or raw[:4] != b"\x7fELF":
        raise ImageError("not an ELF file")
    if raw[4:6] != b"\x01\x01":
        raise ImageError("not a 32-bit little-endian ELF")
    fields = ELF_HEADER.unpack_from(raw)
    if fields[1] != ET_EXEC:
        raise ImageError(f"ELF type {fields[1]} is not an executable (ET_EXEC)")
    phoff, phentsize, phnum = fields[5], fields[9], fields[10]
    if phnum and (phentsize != PROGRAM_HEADER.size or phoff + phnum * phentsize > len(raw)):
        raise ImageError("ELF program header table is truncated or malformed")
    return fields[2], fields[4], phoff, phnum


def _parse_segment(raw: bytes, offset: int) -> Segment | None:
    p_type, p_offset, _, p_paddr, p_filesz, *_ = PROGRAM_HEADER.unpack_from(raw, offset)
    if p_type != PT_LOAD or p_filesz == 0:
        return None
    if p_offset + p_filesz > len(raw):
        raise ImageError(f"segment at 0x{p_paddr:08x} is truncated")
    return Segment(p_paddr, raw[p_offset : p_offset + p_filesz])


def parse_image(raw: bytes) -> Image:
    """Parse ELF32 little-endian executable bytes into loadable segments (by load address)."""
    machine, entry, phoff, phnum = _parse_header(raw)
    offsets = (phoff + n * PROGRAM_HEADER.size for n in range(phnum))
    segments = tuple(s for offset in offsets if (s := _parse_segment(raw, offset)) is not None)
    return Image(machine, entry, segments)


def _in_segments(image: Image, address: int) -> bool:
    return any(s.address <= address < s.end for s in image.segments)


def parse_sram_start_vector(image: Image, spec: FamilySpec) -> StartVector:
    """Return where execution starts after an SRAM load (Cortex-M: from the vector table)."""
    if spec.machine != EM_ARM:
        return StartVector(None, None, image.entry)
    lowest = min(image.segments, key=lambda s: s.address)
    stack_pointer, reset = struct.unpack_from("<II", lowest.content)
    return StartVector(lowest.address, stack_pointer, reset & ~1)


def _check_vector_table(image: Image, spec: FamilySpec, region: Region) -> list[str]:
    lowest = min(image.segments, key=lambda s: s.address)
    if len(lowest.content) < 8:
        return ["SRAM image does not start with a Cortex-M vector table"]
    vector = parse_sram_start_vector(image, spec)
    reset = struct.unpack_from("<I", lowest.content, 4)[0]
    violations = []
    if vector.stack_pointer is not None and not region.start < vector.stack_pointer <= region.end:
        violations.append(f"initial stack pointer 0x{vector.stack_pointer:08x} is outside sram")
    if not _in_segments(image, vector.program_counter):
        violations.append(f"reset vector 0x{reset:08x} is not inside a loaded segment")
    return violations


def _check_start(image: Image, spec: FamilySpec, region: Region, memory: str) -> list[str]:
    boot_check = BOOT_CHECKS.get(spec.family)
    if memory == "flash" and boot_check is not None:
        head = next((s.content for s in image.segments if s.address == region.start), b"")
        violation = boot_check(head)
        return [violation] if violation else []
    if memory == "sram" and spec.machine == EM_ARM:
        return _check_vector_table(image, spec, region)
    return []


def check_image(image: Image, spec: FamilySpec, region: Region, memory: str) -> list[str]:
    """Return violations that make image unsuitable for the family memory region."""
    if image.machine != spec.machine:
        return [f"ELF machine {image.machine} does not match {spec.family} ({spec.machine})"]
    if not image.segments:
        return ["image has no loadable segments"]
    span = f"0x{region.start:08x}-0x{region.end:08x}"
    violations = [
        f"segment 0x{s.address:08x}-0x{s.end:08x} is outside {memory} {span}"
        for s in image.segments
        if not (region.start <= s.address and s.end <= region.end)
    ]
    if not _in_segments(image, image.entry):
        violations.append(f"entry 0x{image.entry:08x} is not inside a loaded segment")
    return violations or _check_start(image, spec, region, memory)


def _check_image_file(
    image_path: Path, spec: FamilySpec, memory: str
) -> tuple[bytes, Image | None, list[str]]:
    region = resolve_region(spec, memory)
    raw = image_path.read_bytes()
    try:
        image = parse_image(raw)
    except ImageError as error:
        return raw, None, [f"{image_path} [ERR_IMAGE]: {error}"]
    return (
        raw,
        image,
        [f"{image_path} [ERR_IMAGE]: {v}" for v in check_image(image, spec, region, memory)],
    )


def check_target(
    board_path: Path,
    *,
    profile_path: Path | None = None,
    image_path: Path | None = None,
    memory: str | None = None,
) -> CheckedTarget:
    """Validate board wiring against REAL_HARDWARE profile and optionally ELF image suitability."""
    if (image_path is None) != (memory is None):
        raise ValueError("--image and --memory must be provided together")
    board = load_board(board_path, require_wiring=image_path is None)
    profile = load_capability_profile(profile_path or default_profile_path(board.family))
    require_real_hardware(profile)
    spec = FAMILY_SPECS[board.family]
    violations = [f"{board_path} [ERR_CAPABILITY]: {v}" for v in check_wiring(profile, board)]
    if image_path is None or memory is None:
        return CheckedTarget(board, spec, b"", None, tuple(violations))
    raw, image, image_violations = _check_image_file(image_path, spec, memory)
    return CheckedTarget(board, spec, raw, image, (*violations, *image_violations))


def build_load_actions(spec: FamilySpec, image: Image, memory: str) -> tuple[str, ...]:
    """Return OpenOCD commands that write, verify, and start the image."""
    if memory == "flash":
        return (f"program {REMOTE_IMAGE} verify reset exit",)
    vector = parse_sram_start_vector(image, spec)
    start: list[str] = []
    if vector.vector_table is not None:
        start.append(f"mww 0x{ARM_VTOR_ADDRESS:08x} 0x{vector.vector_table:08x}")
    if vector.stack_pointer is not None:
        start.append(f"reg sp 0x{vector.stack_pointer:08x}")
    load = (f"load_image {REMOTE_IMAGE}", f"verify_image {REMOTE_IMAGE}")
    if spec.watchdog_clear is not None:
        load = (f"mww 0x{spec.watchdog_clear:08x} 0x{WATCHDOG_ENABLE:08x}", *load)
    return (
        "init",
        "reset halt",
        *load,
        *start,
        f"reg pc 0x{vector.program_counter:08x}",
        "resume",
        "shutdown",
    )


def _last_error_line(output: str) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("Error") or line.startswith("diff ")]
    return (errors or lines or ["no output"])[-1]


def load_checked(
    checked: CheckedTarget, memory: str, host: str, runner: CommandRunner = run_ssh_command
) -> None:
    """Load a violation-free image over SSH and OpenOCD, failing unless it is verified."""
    if checked.image is None or checked.violations:
        raise ValueError("refusing to load an image with violations")
    actions = build_load_actions(checked.spec, checked.image, memory)
    openocd = build_openocd_command(
        checked.spec, checked.board.probe_serial, actions, frame_halt=False
    )
    exit_code, raw_out = runner(build_ssh_argv(host, STAGE_SCRIPT + openocd), checked.raw)
    output = raw_out.decode(errors="replace")
    if VERIFY_FAILURE.search(output):
        raise VerifyError(f"OpenOCD verify failed: {_last_error_line(output)}")
    if exit_code != 0:
        raise ProbeError(f"remote command exited {exit_code}: {_last_error_line(output)}")
    if CONFIRMATION[memory].search(output) is None:
        raise VerifyError("OpenOCD output is missing the verification confirmation")
