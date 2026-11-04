"""Unit tests for ELF32 image suitability checks, target checking, and verified OpenOCD loading."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from elf_fixtures import (
    arm_sram_image,
    build_elf,
    riscv_sram_image,
    rp2040_flash_image,
    rp2350_flash_image,
)
from embedded_control.config import format_capability_profile
from embedded_control.loader import (
    check_crc32_mpeg2,
    check_image,
    check_target,
    load_checked,
    parse_image,
    parse_sram_start_vector,
)
from embedded_control.model import (
    EM_ARM,
    EM_RISCV,
    FAMILY_SPECS,
    MOCKUP_SOURCE,
    CapabilityProfile,
    ImageError,
    ProbeError,
    ProvenanceError,
    VerifyError,
    resolve_region,
)

FLASH_OK = b"** Programming Finished **\n** Verify Started **\n** Verified OK **\n"
SRAM_OK = b"1234 bytes written at address 0x20000000\nverified 14 bytes in 0.01s\n"
VALID_WIRING_TOML = (
    '[board]\nname = "pico"\nfamily = "rp2040"\nprobe_serial = "PROBE00000000002"\n'
    '[[signals]]\nname = "LED_STATUS"\npin = 25\ndir = "out"\nactive = "high"\n'
    '[[signals]]\nname = "BUTTON_USER"\npin = 15\ndir = "in"\nactive = "low"\npull = "up"\n'
    '[[tasks]]\nname = "heartbeat"\nperiod_ms = 500\noffset_ms = 0\n'
)


class _RecordingRunner:
    """Fake SSH runner that records each call and replies with a fixed exit code and output."""

    def __init__(self, output: bytes = FLASH_OK, exit_code: int = 0) -> None:
        self.output, self.exit_code = output, exit_code
        self.calls: list[tuple[list[str], bytes]] = []

    def __call__(self, argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
        self.calls.append((list(argv), stdin))
        return self.exit_code, self.output


def _violations(raw: bytes, family: str, memory: str) -> list[str]:
    spec = FAMILY_SPECS[family]
    return check_image(parse_image(raw), spec, resolve_region(spec, memory), memory)


def _check_and_load(
    tmp_path: Path, family: str, raw: bytes, memory: str, runner: _RecordingRunner
) -> None:
    board = tmp_path / f"{family}.toml"
    board.write_text(f'[board]\nfamily = "{family}"\nprobe_serial = "SERIAL1"\n', encoding="utf-8")
    image = tmp_path / "firmware.elf"
    image.write_bytes(raw)
    checked = check_target(board, image_path=image, memory=memory)
    load_checked(checked, memory, "lab-host-01", runner=runner)


def test_crc32_mpeg2_matches_standard_checksum() -> None:
    assert check_crc32_mpeg2(b"123456789") == 0x0376E6E7


@pytest.mark.parametrize(
    ("raw", "family", "memory"),
    [
        (rp2040_flash_image(), "rp2040", "flash"),
        (rp2350_flash_image(), "rp2350", "flash"),
        (arm_sram_image(), "rp2040", "sram"),
        (arm_sram_image(0x20082000), "rp2350", "sram"),
        (riscv_sram_image(), "esp32c6", "sram"),
    ],
)
def test_suitable_image_passes_without_violations(raw: bytes, family: str, memory: str) -> None:
    assert _violations(raw, family, memory) == []


@pytest.mark.parametrize(
    ("raw", "family", "memory", "expected"),
    [
        (build_elf(EM_RISCV, 0x20000000, [(0x20000000, bytes(8))]), "rp2040", "sram", "machine"),
        (arm_sram_image(), "rp2040", "flash", "outside flash"),
        (rp2040_flash_image(extra=bytes(0x200000)), "rp2040", "flash", "outside flash"),
        (build_elf(EM_RISCV, 0x40810000, [(0x40800000, bytes(4))]), "esp32c6", "sram", "entry"),
        (build_elf(EM_RISCV, 0x40800000, []), "esp32c6", "sram", "no loadable"),
        (rp2040_flash_image(corrupt_boot2=True), "rp2040", "flash", "boot2"),
        (rp2350_flash_image(with_image_def=False), "rp2350", "flash", "IMAGE_DEF"),
        (rp2040_flash_image(), "rp2350", "flash", "IMAGE_DEF"),
        (rp2350_flash_image(), "rp2040", "flash", "boot2"),
        (arm_sram_image(stack_pointer=0x20082000), "rp2040", "sram", "stack pointer"),
    ],
)
def test_unsuitable_image_violations_are_detected(
    raw: bytes, family: str, memory: str, expected: str
) -> None:
    assert any(expected in line for line in _violations(raw, family, memory))


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"MZ" + bytes(60), "not an ELF"),
        (build_elf(EM_ARM, 0, [], elf_class=2), "32-bit little-endian"),
        (build_elf(EM_ARM, 0, [], e_type=1), "ET_EXEC"),
        (build_elf(EM_ARM, 0x20000000, [(0x20000000, bytes(16))])[:-8], "truncated"),
    ],
)
def test_unparseable_image_raises_image_error(raw: bytes, message: str) -> None:
    with pytest.raises(ImageError, match=message):
        parse_image(raw)


def test_sram_start_vectors_for_arm_and_riscv() -> None:
    arm_vec = parse_sram_start_vector(parse_image(arm_sram_image()), FAMILY_SPECS["rp2040"])
    assert (arm_vec.vector_table, arm_vec.stack_pointer, arm_vec.program_counter) == (
        0x20000000,
        0x20042000,
        0x20000008,
    )
    rv_vec = parse_sram_start_vector(parse_image(riscv_sram_image()), FAMILY_SPECS["esp32c6"])
    assert (rv_vec.vector_table, rv_vec.stack_pointer, rv_vec.program_counter) == (
        None,
        None,
        0x40800000,
    )


def test_check_target_validates_provenance_wiring_and_image(tmp_path: Path) -> None:
    wiring_file = tmp_path / "board.toml"
    wiring_file.write_text(VALID_WIRING_TOML, encoding="utf-8")
    assert check_target(wiring_file).violations == ()

    with pytest.raises(ValueError, match="together"):
        check_target(wiring_file, image_path=wiring_file)

    meta = (MOCKUP_SOURCE, "lab-host-01", "PROBE00000000002", "rp2040", "cortex-m0plus")
    mockup_prof = CapabilityProfile(
        *meta, "0x10002927", "0x0bc12477", "swd", 4, 2, "0x20000000", "0x4001c000", 30, True, True
    )
    mockup_file = tmp_path / "mockup.toml"
    mockup_file.write_text(format_capability_profile(mockup_prof), encoding="utf-8")
    with pytest.raises(ProvenanceError):
        check_target(wiring_file, profile_path=mockup_file)

    bad_img = tmp_path / "bad.elf"
    bad_img.write_bytes(riscv_sram_image())
    checked_bad = check_target(wiring_file, image_path=bad_img, memory="sram")
    assert any("[ERR_IMAGE]" in v for v in checked_bad.violations)
    with pytest.raises(ValueError, match="refusing to load"):
        load_checked(checked_bad, "sram", "lab-host-01")


def test_load_checked_verifies_flash_and_sram_across_families(tmp_path: Path) -> None:
    runner, raw = _RecordingRunner(FLASH_OK), rp2040_flash_image()
    _check_and_load(tmp_path, "rp2040", raw, "flash", runner)
    ((argv, stdin),) = runner.calls
    assert stdin == raw and argv[-1].endswith("-c 'program image.elf verify reset exit'")

    runner2350 = _RecordingRunner(FLASH_OK)
    _check_and_load(tmp_path, "rp2350", rp2350_flash_image(), "flash", runner2350)
    assert " openocd-rpi " in runner2350.calls[0][0][-1]

    sram_runner = _RecordingRunner(SRAM_OK)
    _check_and_load(tmp_path, "rp2040", arm_sram_image(), "sram", sram_runner)
    assert "'mww 0x4005b000 0x40000000'" in sram_runner.calls[0][0][-1]

    rv_runner = _RecordingRunner(SRAM_OK)
    _check_and_load(tmp_path, "esp32c6", riscv_sram_image(), "sram", rv_runner)
    assert " openocd-esp32 " in rv_runner.calls[0][0][-1]


@pytest.mark.parametrize(
    ("output", "exit_code", "expected_error"),
    [
        (b"** Verify Started **\nError: checksum mismatch\n", 1, VerifyError),
        (b"diff 0 address 0x20000000. Was 0x00 instead of 0x01\n", 1, VerifyError),
        (b"** Programming Finished **\n", 0, VerifyError),
        (b"Error: unable to find a matching CMSIS-DAP device\n", 1, ProbeError),
    ],
)
def test_load_checked_raises_verify_and_probe_errors(
    tmp_path: Path, output: bytes, exit_code: int, expected_error: type[Exception]
) -> None:
    runner = _RecordingRunner(output, exit_code)
    with pytest.raises(expected_error):
        _check_and_load(tmp_path, "rp2040", rp2040_flash_image(), "flash", runner)
