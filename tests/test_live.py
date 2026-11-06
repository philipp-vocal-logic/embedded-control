"""Live hardware tests across all lab boards; skipped unless HW_LIVE=1."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest

from elf_fixtures import (
    arm_sram_image,
    riscv_sram_image,
    rp2040_flash_image,
    rp2350_flash_image,
)
from embedded_control.cli import main
from embedded_control.model import FAMILY_SPECS

REPOSITORY_ROOT = Path(__file__).resolve().parent.parent
BOARDS = REPOSITORY_ROOT / "boards"
PROFILES = REPOSITORY_ROOT / "profiles"
FIRMWARE_BUILD = Path("~/projects/embedded-c89/build").expanduser()
LIVE_TARGETS = (
    ("PROBE00000000002", "lab-host-01", "rp2040"),
    ("PROBE00000000001", "lab-host-01", "rp2350"),
    ("02:00:00:00:00:01", "lab-host-02", "esp32c6"),
)

pytestmark = pytest.mark.skipif(
    os.environ.get("HW_LIVE") != "1", reason="set HW_LIVE=1 to run live hardware tests"
)


def _image_bytes(family: str, memory: str, fallback: bytes) -> bytes:
    firmware = FIRMWARE_BUILD / family / memory / "firmware.elf"
    return firmware.read_bytes() if firmware.is_file() else fallback


def test_live_discover_extract_and_debug(capsys: pytest.CaptureFixture[str]) -> None:
    for serial, host, family in LIVE_TARGETS:
        assert main(["discover", "--host", host]) == 0
        disc_doc = tomllib.loads(capsys.readouterr().out)
        assert disc_doc["provenance"]["execution_source"] == "REAL_HARDWARE"
        probes = {p["probe_serial"]: p for p in disc_doc["probes"]}
        assert serial in probes and probes[serial]["device"].startswith("/dev/tty")

        board = BOARDS / f"{serial}.toml"
        assert main(["extract", "--board", str(board), "--host", host]) == 0
        ext_doc = tomllib.loads(capsys.readouterr().out)
        exp_doc = tomllib.loads((PROFILES / f"{family}.toml").read_text(encoding="utf-8"))
        assert (ext_doc["debug"], ext_doc["memory"], ext_doc["gpio"]) == (
            exp_doc["debug"],
            exp_doc["memory"],
            exp_doc["gpio"],
        )

        chip_addr = hex(FAMILY_SPECS[family].chip_register_address)
        assert (
            main(["debug", "--board", str(board), "--host", host, "--read-address", chip_addr]) == 0
        )
        dbg_doc = tomllib.loads(capsys.readouterr().out)
        assert dbg_doc["provenance"]["execution_source"] == "REAL_HARDWARE"
        assert "lr" in dbg_doc["registers"] and "status" in dbg_doc["registers"]
        assert dbg_doc["memory_words"][0]["word"] == ext_doc["target"]["chip_identifier"]


@pytest.mark.parametrize(
    ("serial", "host", "family", "fallback"),
    [
        ("PROBE00000000002", "lab-host-01", "rp2040", rp2040_flash_image()),
        ("PROBE00000000001", "lab-host-01", "rp2350", rp2350_flash_image()),
    ],
)
def test_live_flash_load_is_verified(
    tmp_path: Path, serial: str, host: str, family: str, fallback: bytes
) -> None:
    image = tmp_path / "flash.elf"
    image.write_bytes(_image_bytes(family, "flash", fallback))
    board = BOARDS / f"{serial}.toml"
    assert (
        main(
            [
                "load",
                "--board",
                str(board),
                "--image",
                str(image),
                "--memory",
                "flash",
                "--host",
                host,
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    ("serial", "host", "family", "fallback"),
    [
        ("PROBE00000000002", "lab-host-01", "rp2040", arm_sram_image(0x20042000)),
        ("PROBE00000000001", "lab-host-01", "rp2350", arm_sram_image(0x20082000)),
        ("02:00:00:00:00:01", "lab-host-02", "esp32c6", riscv_sram_image()),
    ],
)
def test_live_sram_load_is_verified(
    tmp_path: Path, serial: str, host: str, family: str, fallback: bytes
) -> None:
    image = tmp_path / "image.elf"
    image.write_bytes(_image_bytes(family, "sram", fallback))
    board = BOARDS / f"{serial}.toml"
    assert (
        main(
            [
                "load",
                "--board",
                str(board),
                "--image",
                str(image),
                "--memory",
                "sram",
                "--host",
                host,
            ]
        )
        == 0
    )


@pytest.mark.parametrize(
    ("serial", "host", "family"),
    [
        ("PROBE00000000002", "lab-host-01", "rp2040"),
        ("PROBE00000000001", "lab-host-01", "rp2350"),
        ("02:00:00:00:00:01", "lab-host-02", "esp32c6"),
    ],
)
def test_live_sram_trace_and_rpc_roundtrip(
    capsys: pytest.CaptureFixture[str], serial: str, host: str, family: str
) -> None:
    board = BOARDS / f"{serial}.toml"
    image = FIRMWARE_BUILD / family / "sram" / "firmware.elf"
    if not board.is_file() or not image.is_file():
        pytest.skip(f"missing {board} or {image}")
    assert (
        main(
            [
                "load",
                "--board",
                str(board),
                "--image",
                str(image),
                "--memory",
                "sram",
                "--host",
                host,
            ]
        )
        == 0
    )
    capsys.readouterr()

    base_args = ["--board", str(board), "--image", str(image), "--host", host]
    assert main(["rpc", *base_args, "--service", "switch-mode", "--args", "1"]) == 0
    mode_doc = tomllib.loads(capsys.readouterr().out)
    assert mode_doc["provenance"]["execution_source"] == "REAL_HARDWARE"
    assert (mode_doc["rpc"]["status"], mode_doc["rpc"]["detail"]) == (0, 1)

    assert (
        main(["rpc", *base_args, "--service", "set-flag", "--args", "1", "1", "--wait-ms", "60"])
        == 0
    )
    flag_doc = tomllib.loads(capsys.readouterr().out)
    assert (flag_doc["rpc"]["status"], flag_doc["rpc"]["detail"]) == (0, 1)

    assert main(["rpc", *base_args, "--service", "switch-mode", "--args", "0"]) == 0
    capsys.readouterr()

    assert main(["trace", *base_args]) == 0
    trace_doc = tomllib.loads(capsys.readouterr().out)
    assert trace_doc["provenance"]["execution_source"] == "REAL_HARDWARE"
    button_states = [
        p["arguments"] for p in trace_doc["packets"] if p["message_id"] == "0x00000202"
    ]
    assert [1, 3] in button_states
