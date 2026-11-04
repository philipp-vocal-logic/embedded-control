"""SSH subprocess transport, OpenOCD & UART command builders, and memory/ELF symbol parsers."""

from __future__ import annotations

import re
import shlex
import subprocess
from collections.abc import Callable, Sequence

from embedded_control.model import (
    DEVICE_PATTERN,
    FAMILY_SPECS,
    MOCKUP_SOURCE,
    REAL_HARDWARE_SOURCE,
    TOKEN_PATTERN,
    FamilySpec,
    MemoryWord,
    ProbeError,
)

CommandRunner = Callable[[Sequence[str], bytes], tuple[int, bytes]]

MDW_LINE_PATTERN = re.compile(r"^(0x[0-9a-fA-F]{8}):\s+((?:[0-9a-fA-F]{8}\s*)+)", re.MULTILINE)
REGISTER_PATTERN = re.compile(r"^(pc|sp)\s+\(/32\):\s+(0x[0-9a-fA-F]{8})", re.MULTILINE)


def run_ssh_command(argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
    """Run an SSH subprocess with optional stdin bytes and return (returncode, output_bytes)."""
    try:
        completed = subprocess.run(
            list(argv), input=stdin, capture_output=True, check=False, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProbeError(f"SSH command failed to execute: {error}") from error
    if completed.returncode == 0 and completed.stdout:
        return 0, completed.stdout
    combined = b"\n".join(part for part in (completed.stdout, completed.stderr) if part)
    return completed.returncode, combined


def run_checked_ssh(runner: CommandRunner, argv: Sequence[str], stdin: bytes = b"") -> bytes:
    """Execute argv via runner and raise ProbeError on any non-zero exit code."""
    exit_code, output = runner(argv, stdin)
    if exit_code != 0:
        text = output.decode(errors="replace").strip()
        detail = text.splitlines()[-1] if text else f"exit code {exit_code}"
        raise ProbeError(f"remote command exited {exit_code}: {detail}")
    return output


def resolve_execution_source(runner: CommandRunner) -> str:
    """Return REAL_HARDWARE only for the genuine SSH subprocess runner, else MOCKUP."""
    return REAL_HARDWARE_SOURCE if runner is run_ssh_command else MOCKUP_SOURCE


def validate_token(label: str, token: str, pattern: re.Pattern[str] = TOKEN_PATTERN) -> str:
    """Ensure host, probe_serial, or device token matches the safe character pattern."""
    cleaned = token.strip()
    if pattern.match(cleaned) is None:
        raise ValueError(f"'{label}' must match {pattern.pattern}: '{token}'")
    return cleaned


def resolve_family_spec(family: str) -> FamilySpec:
    """Return the FamilySpec for a supported silicon family or raise ValueError."""
    if family not in FAMILY_SPECS:
        raise ValueError(f"unsupported family '{family}'; expected one of {sorted(FAMILY_SPECS)}")
    return FAMILY_SPECS[family]


def build_ssh_argv(host: str, remote_command: str) -> list[str]:
    """Build a non-interactive SSH command argument vector."""
    valid_host = validate_token("host", host)
    return ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", valid_host, remote_command]


def build_openocd_command(
    spec: FamilySpec,
    probe_serial: str,
    actions: Sequence[str],
    *,
    frame_halt: bool = True,
) -> str:
    """Build a single-shot stateless OpenOCD command line for target interrogation or loading."""
    serial = validate_token("probe_serial", probe_serial)
    binary, *args = shlex.split(spec.openocd_command)
    steps = ("init", "halt", *actions, "resume", "shutdown") if frame_halt else tuple(actions)
    return shlex.join(
        [binary, "-c", f"adapter serial {serial}", *args, *(p for s in steps for p in ("-c", s))]
    )


def build_uart_command(
    device: str, baud: int, byte_count: int, timeout_ms: int, write: bool
) -> str:
    """Build a remote shell command to configure a TTY and read (or write+read) frames."""
    valid_device = validate_token("device", device, DEVICE_PATTERN)
    if baud < 1 or byte_count < 1 or timeout_ms < 1:
        raise ValueError("baud, byte_count, and timeout_ms must be >= 1")
    stty = f"stty -F {shlex.quote(valid_device)} {baud} raw -echo"
    tx = f"cat > {shlex.quote(valid_device)} && " if write else ""
    rx = (
        f"timeout {timeout_ms / 1000.0:.3f} head -c {byte_count} "
        f"{shlex.quote(valid_device)} || true"
    )
    return f"{stty} && {tx}({rx})"


def collect_memory_history(openocd_output: str) -> dict[int, list[int]]:
    """Collect all 32-bit words emitted by OpenOCD mdw lines keyed by byte address."""
    history: dict[int, list[int]] = {}
    for addr_text, words_text in MDW_LINE_PATTERN.findall(openocd_output):
        line_address = int(addr_text, 16)
        for offset, word_hex in enumerate(words_text.split()):
            history.setdefault(line_address + 4 * offset, []).append(int(word_hex, 16))
    return history


def parse_memory_words(
    openocd_output: str, base_address: int, word_count: int
) -> tuple[MemoryWord, ...]:
    """Extract initial 32-bit words dumped by OpenOCD mdw starting at base_address."""
    if word_count < 1:
        raise ValueError("'word_count' must be >= 1")
    history = collect_memory_history(openocd_output)
    result: list[MemoryWord] = []
    for index in range(word_count):
        target_addr = base_address + 4 * index
        if target_addr not in history:
            raise ProbeError(f"OpenOCD memory read missing word at 0x{target_addr:08x}")
        result.append(MemoryWord(f"0x{target_addr:08x}", f"0x{history[target_addr][0]:08x}"))
    return tuple(result)


def read_ints(openocd_output: str, base_address: int, word_count: int) -> list[int]:
    """Return initial 32-bit integer values dumped by OpenOCD mdw starting at base_address."""
    return [int(w.word, 16) for w in parse_memory_words(openocd_output, base_address, word_count)]
