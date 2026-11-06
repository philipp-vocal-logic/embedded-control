"""CLI integration tests for unified hw subcommands, output formatting, and POSIX exit codes."""

from __future__ import annotations

import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest

from elf_fixtures import (
    build_elf_with_symbols,
    build_ringbuffer_words,
    riscv_sram_image,
    rp2040_flash_image,
)
from embedded_control.cli import main
from embedded_control.config import format_capability_profile, parse_capability_profile
from embedded_control.dlt import encode_packet, encode_uart_frame
from embedded_control.model import (
    DLT_RINGBUFFER_BYTES,
    DLT_RPC_RESPONSE_ID,
    MOCKUP_SOURCE,
    CapabilityProfile,
    ProbeError,
)

TRACE_ADDR = 0x20000B08
RPC_ADDR = 0x200010B4
FLASH_OK = b"** Programming Finished **\n** Verify Started **\n** Verified OK **\n"
VALID_WIRING_TOML = (
    '[board]\nname = "pico"\nfamily = "rp2040"\nprobe_serial = "PROBE00000000002"\n'
    '[[signals]]\nname = "LED_STATUS"\npin = 25\ndir = "out"\nactive = "high"\n'
    '[[signals]]\nname = "BUTTON_USER"\npin = 15\ndir = "in"\nactive = "low"\npull = "up"\n'
    '[[tasks]]\nname = "heartbeat"\nperiod_ms = 500\noffset_ms = 0\n'
)
MOCKUP_SYSFS_OUTPUT = (
    b"2e8a:000c\tPROBE00000000002\tDebug Probe (CMSIS-DAP)\tttyACM2\n"
    b"1d6b:0002\t0000:00:14.0\txHCI Host Controller\n"
)
MOCKUP_RP2350_OPENOCD_OUTPUT = b"""
Info : SWD DPIDR 0x4c013477
Info : [rp2350.dap.core0] Cortex-M33 r1p0 processor detected
Info : [rp2350.dap.core0] target has 8 breakpoints, 4 watchpoints
pc (/32): 0x10003384
sp (/32): 0x20081f00
lr (/32): 0x20000a23
xpsr (/32): 0xa9000000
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


def _format_mdw(base_address: int, words: Sequence[int]) -> bytes:
    lines: list[str] = []
    for offset in range(0, len(words), 8):
        chunk = " ".join(f"{w:08x}" for w in words[offset : offset + 8])
        lines.append(f"0x{base_address + 4 * offset:08x}: {chunk}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class _SequenceRunner:
    """Fake SSH runner that returns scripted byte outputs in order."""

    def __init__(self, outputs: Sequence[bytes], exit_code: int = 0) -> None:
        self.outputs = list(outputs)
        self.exit_code = exit_code

    def __call__(self, argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
        return self.exit_code, self.outputs.pop(0)


def _setup_dlt_files(tmp_path: Path) -> tuple[Path, Path]:
    board = tmp_path / "board.toml"
    board.write_text(VALID_WIRING_TOML, encoding="utf-8")
    image = tmp_path / "firmware.elf"
    elf = build_elf_with_symbols(
        [
            ("trace_ringbuffer", TRACE_ADDR, DLT_RINGBUFFER_BYTES),
            ("rpc_ringbuffer", RPC_ADDR, DLT_RINGBUFFER_BYTES),
        ]
    )
    image.write_bytes(elf)
    return board, image


def test_cli_discover_extract_and_debug_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner = _SequenceRunner([MOCKUP_SYSFS_OUTPUT])
    assert main(["discover", "--host", "lab-host-01"], runner=runner) == 0
    disc_out = capsys.readouterr().out
    assert 'device = "/dev/ttyACM2"' in disc_out and "1d6b:0002" not in disc_out

    board = tmp_path / "rp2350.toml"
    board.write_text(
        '[board]\nfamily = "rp2350"\nprobe_serial = "PROBE00000000001"\n', encoding="utf-8"
    )
    out_file = tmp_path / "rp2350_profile.toml"
    assert (
        main(
            ["extract", "--board", str(board), "--host", "srv", "--output", str(out_file)],
            runner=_SequenceRunner([MOCKUP_RP2350_OPENOCD_OUTPUT]),
        )
        == 0
    )
    capsys.readouterr()
    assert parse_capability_profile(out_file.read_text(encoding="utf-8")).core == "cortex-m33"

    tick_elf = tmp_path / "tick.elf"
    tick_elf.write_bytes(build_elf_with_symbols([("tick_ms", 0x20000000, 4)]))
    dbg_args = [
        "debug",
        f"--board={board}",
        "--host=lab-host-01",
        f"--image={tick_elf}",
        "--symbol=tick_ms",
    ]
    assert main(dbg_args, runner=_SequenceRunner([MOCKUP_RP2350_OPENOCD_OUTPUT])) == 0
    debug_out = capsys.readouterr().out
    assert 'lr = "0x20000a23"' in debug_out and 'word = "0x20082000"' in debug_out

    smoke_args = ["smoke", f"--board={board}", f"--image={tick_elf}", "--host=srv", "--seconds=0.1"]
    smoke_runner = _SequenceRunner([MOCKUP_RP2350_OPENOCD_OUTPUT, MOCKUP_RP2350_OPENOCD_OUTPUT])
    assert main(smoke_args, runner=smoke_runner) == 1
    assert "[ERR_RATE]" in capsys.readouterr().out


def test_cli_check_and_load_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wiring_file = tmp_path / "board.toml"
    wiring_file.write_text(VALID_WIRING_TOML, encoding="utf-8")
    assert main(["check", "--board", str(wiring_file)]) == 0
    assert capsys.readouterr().out == ""

    bad_wiring = tmp_path / "bad_board.toml"
    bad_wiring.write_text(VALID_WIRING_TOML.replace("pin = 25", "pin = 45"), encoding="utf-8")
    assert main(["check", "--board", str(bad_wiring)]) == 1
    assert "[ERR_CAPABILITY]" in capsys.readouterr().out

    pico2w_bad = tmp_path / "pico2w_bad.toml"
    pico2w_bad.write_text(
        VALID_WIRING_TOML.replace('family = "rp2040"', 'family = "rp2350"\nvariant = "pico2_w"'),
        encoding="utf-8",
    )
    assert main(["check", "--board", str(pico2w_bad)]) == 1
    assert "reserved on board variant 'pico2_w'" in capsys.readouterr().out

    bad_img = tmp_path / "bad.elf"
    bad_img.write_bytes(riscv_sram_image())
    assert (
        main(["check", "--board", str(wiring_file), "--image", str(bad_img), "--memory", "sram"])
        == 1
    )
    assert "[ERR_IMAGE]" in capsys.readouterr().out

    good_img = tmp_path / "good.elf"
    good_img.write_bytes(rp2040_flash_image())
    assert (
        main(
            [
                "load",
                "--board",
                str(wiring_file),
                "--image",
                str(good_img),
                "--memory",
                "flash",
                "--host",
                "lab-host-01",
            ],
            runner=_SequenceRunner([FLASH_OK]),
        )
        == 0
    )
    assert capsys.readouterr().out == ""


def test_cli_trace_and_rpc_sram_and_uart_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    board, image = _setup_dlt_files(tmp_path)
    pkt = encode_packet(0x0101, (0,), counter=0, timestamp_ms=50)
    trace_runner = _SequenceRunner([_format_mdw(TRACE_ADDR, build_ringbuffer_words([pkt]))])
    assert (
        main(
            ["trace", "--board", str(board), "--image", str(image), "--host", "lab-host-01"],
            runner=trace_runner,
        )
        == 0
    )
    assert tomllib.loads(capsys.readouterr().out)["ringbuffer"]["count"] == 1

    empty_rpc = build_ringbuffer_words([])
    pre_out = _format_mdw(RPC_ADDR, empty_rpc[:11]) + _format_mdw(TRACE_ADDR, [0])
    error_resp = encode_packet(DLT_RPC_RESPONSE_ID, (5, 0), severity_code=2)
    post_out = _format_mdw(RPC_ADDR, empty_rpc[:3]) + _format_mdw(
        TRACE_ADDR, build_ringbuffer_words([error_resp], writes=1)
    )
    assert (
        main(
            [
                "rpc",
                "--board",
                str(board),
                "--image",
                str(image),
                "--host",
                "lab-host-01",
                "--service",
                "set-flag",
                "--args",
                "0",
                "1",
            ],
            runner=_SequenceRunner([pre_out, post_out]),
        )
        == 1
    )
    assert "[ERR_RPC]: service 0x00000302 returned status 5" in capsys.readouterr().out

    trace_frame = encode_uart_frame(encode_packet(0x0202, (1, 3), timestamp_ms=120))
    rpc_resp = encode_uart_frame(encode_packet(DLT_RPC_RESPONSE_ID, (0, 0)))
    uart_runner = _SequenceRunner([MOCKUP_SYSFS_OUTPUT, trace_frame, rpc_resp])
    assert (
        main(
            ["trace", "--transport", "uart", "--board", str(board), "--host", "lab-host-01"],
            runner=uart_runner,
        )
        == 0
    )
    assert tomllib.loads(capsys.readouterr().out)["packets"][0]["arguments"] == [1, 3]
    assert (
        main(
            [
                "rpc",
                "--transport",
                "uart",
                "--host",
                "lab-host-01",
                "--device",
                "/dev/ttyACM0",
                "--service",
                "0x0302",
                "--args",
                "0",
                "1",
            ],
            runner=uart_runner,
        )
        == 0
    )
    assert tomllib.loads(capsys.readouterr().out)["rpc"]["status"] == 0


def test_cli_error_tags_and_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    board, image = _setup_dlt_files(tmp_path)
    meta = (MOCKUP_SOURCE, "lab-host-01", "SERIAL1", "rp2040", "cortex-m0plus")
    mockup_prof = CapabilityProfile(
        *meta, 0x10002927, 0x0BC12477, "swd", 4, 2, 0x20000000, 0x4001C000, 30, True, True
    )
    mockup_file = tmp_path / "mockup.toml"
    mockup_file.write_text(format_capability_profile(mockup_prof), encoding="utf-8")
    assert main(["check", "--board", str(board), "--profile", str(mockup_file)]) == 2
    assert "[ERR_PROVENANCE]" in capsys.readouterr().err

    flash_img = tmp_path / "flash.elf"
    flash_img.write_bytes(rp2040_flash_image())
    assert (
        main(
            [
                "load",
                "--board",
                str(board),
                "--image",
                str(flash_img),
                "--memory",
                "flash",
                "--host",
                "lab-host-01",
            ],
            runner=_SequenceRunner([b"** Programming Finished **\n"]),
        )
        == 2
    )
    assert "[ERR_VERIFY]" in capsys.readouterr().err

    assert (
        main(
            ["trace", "--transport", "uart", "--host", "lab-host-01"],
            runner=_SequenceRunner([b"none"]),
        )
        == 2
    )
    assert "[ERR_PROTOCOL]" in capsys.readouterr().err

    def _failing_runner(argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
        raise ProbeError("CMSIS-DAP probe disconnected")

    assert (
        main(
            ["trace", "--board", str(board), "--image", str(image), "--host", "lab-host-01"],
            runner=_failing_runner,
        )
        == 2
    )
    assert "[ERR_PROBE]" in capsys.readouterr().err

    assert main(["trace", "--transport", "sram", "--host", "lab-host-01"]) == 2
    assert "[ERR_CONFIG]" in capsys.readouterr().err
