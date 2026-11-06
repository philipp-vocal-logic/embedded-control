"""Unit tests for AUTOSAR DLT v1 codec, SRAM ringbuffer inspection/RPC, and UART transport."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from elf_fixtures import build_elf_with_symbols, build_ringbuffer_words
from embedded_control.dlt import (
    MAX_FRAME_BYTES,
    decode_packet,
    encode_packet,
    encode_uart_frame,
    parse_elf_symbol,
    parse_service_id,
    parse_uart_stream,
    plan_ringbuffer_push,
    rpc_sram,
    rpc_uart,
    trace_sram,
    trace_uart,
    unpack_ringbuffer,
)
from embedded_control.model import (
    DLT_RINGBUFFER_BYTES,
    DLT_RPC_RESPONSE_ID,
    ImageError,
    ProtocolError,
)

TRACE_ADDR = 0x20000B08
RPC_ADDR = 0x200010B4


def _format_mdw(base_address: int, words: Sequence[int]) -> bytes:
    lines: list[str] = []
    for offset in range(0, len(words), 8):
        chunk = " ".join(f"{w:08x}" for w in words[offset : offset + 8])
        lines.append(f"0x{base_address + 4 * offset:08x}: {chunk}")
    return ("\n".join(lines) + "\n").encode("utf-8")


class _SequenceRunner:
    """Fake SSH runner that records calls and returns scripted byte outputs."""

    def __init__(self, outputs: Sequence[bytes]) -> None:
        self.outputs = list(outputs)
        self.calls: list[tuple[list[str], bytes]] = []

    def __call__(self, argv: Sequence[str], stdin: bytes = b"") -> tuple[int, bytes]:
        self.calls.append((list(argv), stdin))
        return 0, self.outputs.pop(0)


def _setup_files(tmp_path: Path, family: str = "rp2040") -> tuple[Path, Path]:
    board = tmp_path / "board.toml"
    board.write_text(f'[board]\nfamily = "{family}"\nprobe_serial = "SERIAL1"\n', encoding="utf-8")
    image = tmp_path / "firmware.elf"
    elf = build_elf_with_symbols(
        [
            ("trace_ringbuffer", TRACE_ADDR, DLT_RINGBUFFER_BYTES),
            ("rpc_ringbuffer", RPC_ADDR, DLT_RINGBUFFER_BYTES),
        ]
    )
    image.write_bytes(elf)
    return board, image


def test_encode_and_decode_packet_matches_embedded_c89_layout() -> None:
    raw = encode_packet(
        0x01020304, (0x11223344, -256), counter=7, timestamp_ms=150, severity_code=2
    )
    assert len(raw) == 34
    decoded = decode_packet(raw)
    assert (decoded.counter, decoded.timestamp_ms, decoded.severity) == (7, 150, "ERROR")
    assert (decoded.ecu_id, decoded.app_id, decoded.context_id) == ("ECU1", "APP1", "STAT")
    assert (decoded.message_id, decoded.arguments) == (0x01020304, (0x11223344, -256))


@pytest.mark.parametrize(
    ("bad_bytes", "match"),
    [
        (b"\x00" * 26, "0x35"),
        (encode_packet(1, (2,))[:-2], "length"),
        (b"\x35\x00\x00\x1aECU1\x00\x00\x00\x00\x70\x00APP1STAT\x01\x00\x00\x00", "MSIN"),
    ],
)
def test_decode_packet_rejects_malformed_bytes(bad_bytes: bytes, match: str) -> None:
    with pytest.raises(ProtocolError, match=match):
        decode_packet(bad_bytes)


def test_uart_frame_stream_resynchronizes_and_honors_limit() -> None:
    first = encode_uart_frame(encode_packet(0x0101, (0,), counter=1, timestamp_ms=10))
    second = encode_uart_frame(encode_packet(0x0102, (1,), counter=2, timestamp_ms=20))
    noisy_stream = b"\xff\x00noise" + first + b"gap" + second
    packets = parse_uart_stream(noisy_stream)
    assert [p.message_id for p in packets] == [0x0101, 0x0102]
    limited = parse_uart_stream(noisy_stream, limit=1)
    assert len(limited) == 1 and limited[0].message_id == 0x0101


@pytest.mark.parametrize(
    "bad_stream",
    [b"none", b"DLS\x01\x35\x00", b"DLS\x01\x35\x00\x00\x1eECU1"],
)
def test_parse_uart_stream_rejects_missing_or_truncated_frames(bad_stream: bytes) -> None:
    with pytest.raises(ProtocolError):
        parse_uart_stream(bad_stream)


def test_ringbuffer_unpack_and_push_handle_wrap_and_overwrite() -> None:
    p1 = encode_packet(0x0101, (10,), counter=1)
    p2 = encode_packet(0x0102, (20,), counter=2)
    p3 = encode_packet(0x0103, (30,), counter=3)
    words = build_ringbuffer_words([p1, p2], capacity=2, head=0, writes=2, overwrites=0)
    writes = plan_ringbuffer_push(words[:11], p3, 0x20002000)
    memory = {0x20002000 + 4 * i: w for i, w in enumerate(words)}
    for addr, word in writes:
        memory[addr] = word
    updated = unpack_ringbuffer([memory[0x20002000 + 4 * i] for i in range(363)])
    assert (updated.write_count, updated.overwrite_count, updated.count) == (3, 1, 2)
    assert [p.message_id for p in updated.packets] == [0x0102, 0x0103]


def test_parse_elf_symbol_and_service_id_resolution() -> None:
    elf = build_elf_with_symbols(
        [("trace_ringbuffer", 0x20000B08, DLT_RINGBUFFER_BYTES), ("tick_ms", 0x200010B4, 4)]
    )
    assert parse_elf_symbol(elf, "trace_ringbuffer") == 0x20000B08
    with pytest.raises(ImageError, match="not an ELF"):
        parse_elf_symbol(b"not_an_elf", "trace_ringbuffer")
    with pytest.raises(ValueError, match="size"):
        parse_elf_symbol(elf, "tick_ms")
    with pytest.raises(ValueError, match="missing"):
        parse_elf_symbol(elf, "missing_symbol")
    assert parse_service_id("switch-mode") == 0x0301
    assert parse_service_id("0x0302") == 0x0302


def test_trace_and_rpc_sram_check_ringbuffers(tmp_path: Path) -> None:
    board, image = _setup_files(tmp_path, family="rp2350")
    pkt = encode_packet(0x0101, (0,), counter=0, timestamp_ms=50)
    trace_runner = _SequenceRunner([_format_mdw(TRACE_ADDR, build_ringbuffer_words([pkt]))])
    report = trace_sram(board, image, "lab-host-01", runner=trace_runner)
    assert report.ringbuffer is not None and report.ringbuffer.count == 1

    empty_rpc = build_ringbuffer_words([])
    pre_out = _format_mdw(RPC_ADDR, empty_rpc[:11]) + _format_mdw(TRACE_ADDR, [1])
    resp_pkt = encode_packet(DLT_RPC_RESPONSE_ID, (0, 1))
    post_out = _format_mdw(RPC_ADDR, empty_rpc[:3]) + _format_mdw(
        TRACE_ADDR, build_ringbuffer_words([pkt, resp_pkt], writes=2)
    )
    rpc_runner = _SequenceRunner([pre_out, post_out])
    rpc_report = rpc_sram(board, image, "lab-host-01", 0x0301, (1,), runner=rpc_runner)
    assert (rpc_report.status, rpc_report.detail) == (0, 1)
    assert "openocd-rpi" in rpc_runner.calls[1][0][-1]

    stalled = build_ringbuffer_words([encode_packet(0x0301, (1,))])
    stalled_pre = _format_mdw(RPC_ADDR, stalled[:11]) + _format_mdw(TRACE_ADDR, [1])
    stalled_post = _format_mdw(RPC_ADDR, stalled[:3]) + _format_mdw(TRACE_ADDR, stalled)
    with pytest.raises(ProtocolError, match="did not consume"):
        rpc_sram(
            board,
            image,
            "lab-host-01",
            0x0302,
            (0, 1),
            runner=_SequenceRunner([stalled_pre, stalled_post]),
        )


def test_trace_and_rpc_uart_decode_serial_frames() -> None:
    trace_frame = b"tail" + encode_uart_frame(encode_packet(0x0202, (1, 3), timestamp_ms=120))
    rpc_resp = encode_uart_frame(encode_packet(DLT_RPC_RESPONSE_ID, (0, 0)))
    runner = _SequenceRunner([trace_frame, rpc_resp])
    trace_rep = trace_uart("lab-host-01", "/dev/ttyACM0", runner=runner)
    assert trace_rep.packets[0].arguments == (1, 3)
    assert f"head -c {2 * MAX_FRAME_BYTES}" in runner.calls[0][0][-1]

    rpc_rep = rpc_uart("lab-host-01", "/dev/ttyACM0", 0x0302, (0, 1), runner=runner)
    assert rpc_rep.status == 0
