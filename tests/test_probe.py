"""Unit tests for SSH subprocess execution, OpenOCD/UART command builders, and mdw parsers."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

import pytest

from embedded_control.model import FAMILY_SPECS, MOCKUP_SOURCE, REAL_HARDWARE_SOURCE, ProbeError
from embedded_control.probe import (
    build_openocd_command,
    build_ssh_argv,
    build_uart_command,
    parse_memory_words,
    read_ints,
    resolve_execution_source,
    resolve_family_spec,
    run_checked_ssh,
    run_ssh_command,
)


def _dummy_runner(argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
    return 0, b""


def test_resolve_execution_source_distinguishes_real_and_mockup_runners() -> None:
    assert resolve_execution_source(run_ssh_command) == REAL_HARDWARE_SOURCE
    assert resolve_execution_source(_dummy_runner) == MOCKUP_SOURCE


def test_run_ssh_command_captures_output_and_raises_probe_error() -> None:
    assert run_ssh_command(["sh", "-c", "cat; echo done >&2; exit 3"], b"abc") == (
        3,
        b"abc\ndone\n",
    )
    with pytest.raises(ProbeError):
        run_ssh_command(["/nonexistent/ssh"], b"")


def test_run_checked_ssh_raises_probe_error_on_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            args=["ssh"], returncode=255, stdout=b"", stderr=b"refused"
        )

    monkeypatch.setattr(subprocess, "run", _fake_run)
    with pytest.raises(ProbeError, match="exited 255: refused"):
        run_checked_ssh(run_ssh_command, ["ssh", "unreachable-host", "true"])


def test_build_ssh_openocd_and_uart_commands_validate_tokens() -> None:
    assert resolve_family_spec("rp2040") == FAMILY_SPECS["rp2040"]
    with pytest.raises(ValueError, match="unsupported family"):
        resolve_family_spec("stm32")

    argv = build_ssh_argv("lab-host-01", "true")
    assert argv[0] == "ssh" and argv[-2:] == ["lab-host-01", "true"]
    with pytest.raises(ValueError, match="host"):
        build_ssh_argv("-oProxyCommand=sh", "true")

    openocd = build_openocd_command(FAMILY_SPECS["rp2350"], "PROBE00000000001", ("reg pc",))
    assert "openocd-rpi" in openocd and "adapter serial PROBE00000000001" in openocd
    with pytest.raises(ValueError, match="probe_serial"):
        build_openocd_command(FAMILY_SPECS["rp2350"], "bad;[tcl]", ("reg pc",))

    uart_command = build_uart_command("/dev/ttyACM0", 115200, 64, 1000, write=True)
    assert "stty -F /dev/ttyACM0 115200" in uart_command and "cat > /dev/ttyACM0" in uart_command
    with pytest.raises(ValueError, match="device"):
        build_uart_command("/tmp/not_a_tty", 115200, 64, 1000, write=False)
    with pytest.raises(ValueError, match=">= 1"):
        build_uart_command("/dev/ttyACM0", 0, 64, 1000, write=False)


def test_parse_memory_words_and_read_ints_extract_mdw_history() -> None:
    mdw_output = "0x40000000: 20004927 00000001\n0x40000000: 11111111\n"
    words = parse_memory_words(mdw_output, 0x40000000, 2)
    assert [(w.address, w.word) for w in words] == [
        ("0x40000000", "0x20004927"),
        ("0x40000004", "0x00000001"),
    ]
    assert read_ints(mdw_output, 0x40000000, 2) == [0x20004927, 0x00000001]
    with pytest.raises(ValueError, match="word_count"):
        parse_memory_words(mdw_output, 0x40000000, 0)
    with pytest.raises(ProbeError, match="missing word"):
        parse_memory_words(mdw_output, 0x40000008, 1)
