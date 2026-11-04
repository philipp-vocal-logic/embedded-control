"""AUTOSAR DLT v1 codec, SRAM ringbuffer inspection/RPC, and UART stream transport."""

from __future__ import annotations

import struct
from collections.abc import Sequence
from pathlib import Path

from embedded_control.config import load_board
from embedded_control.model import (
    DLT_RPC_RESPONSE_ID,
    FAMILY_SPECS,
    DltPacket,
    ProtocolError,
    RingbufferState,
    RpcReport,
    TraceReport,
)
from embedded_control.probe import (
    CommandRunner,
    build_openocd_command,
    build_ssh_argv,
    build_uart_command,
    read_ints,
    resolve_execution_source,
    run_checked_ssh,
    run_ssh_command,
)

DLT_SERIAL_MAGIC, DLT_HTYP_STANDARD = b"DLS\x01", 0x35
DLT_HEADER_BYTES, DLT_MIN_PACKET_BYTES, DLT_MAX_ARGUMENTS = 22, 26, 4
DLT_TICKS_PER_MS = 10
DLT_RINGBUFFER_BYTES, DLT_RINGBUFFER_MAX_SLOTS, DLT_RINGBUFFER_SLOT_BYTES = 1452, 32, 44
DLT_RINGBUFFER_HEADER_WORDS, DLT_RINGBUFFER_TOTAL_WORDS = 11, 363
DEFAULT_ECU, DEFAULT_APP, DEFAULT_CTX = b"ECU1", b"APP1", b"STAT"
MAX_FRAME_BYTES = len(DLT_SERIAL_MAGIC) + DLT_HEADER_BYTES + 4 + 4 * DLT_MAX_ARGUMENTS

SERVICE_ALIASES: dict[str, int] = {"switch-mode": 0x0301, "set-flag": 0x0302}
SEVERITY_NAMES = ("", "FATAL", "ERROR", "WARN", "INFO", "DEBUG", "VERBOSE")
PACKET_HEADER = struct.Struct(">BBH4sIBB4s4s")
ELF_HEADER = struct.Struct("<16sHHIIIIIHHHHHH")
SECTION_HEADER = struct.Struct("<IIIIIIIIII")
SYMBOL_ENTRY = struct.Struct("<IIIBBH")
SHT_SYMTAB = 2


def encode_packet(
    message_id: int,
    arguments: Sequence[int] = (),
    counter: int = 0,
    timestamp_ms: int = 0,
    severity_code: int = 4,
) -> bytes:
    """Encode an AUTOSAR DLT v1 non-verbose packet matching embedded-c89 dlt_logger."""
    if len(arguments) > DLT_MAX_ARGUMENTS or not 1 <= severity_code < len(SEVERITY_NAMES):
        raise ValueError("invalid DLT argument count or severity code")
    length = DLT_HEADER_BYTES + 4 + 4 * len(arguments)
    ticks = (timestamp_ms * DLT_TICKS_PER_MS) & 0xFFFFFFFF
    std = (DLT_HTYP_STANDARD, counter & 0xFF, length, DEFAULT_ECU, ticks)
    ext = (severity_code << 4, len(arguments), DEFAULT_APP, DEFAULT_CTX)
    payload = struct.pack(f"<I{len(arguments)}i", message_id & 0xFFFFFFFF, *arguments)
    return PACKET_HEADER.pack(*std, *ext) + payload


def encode_uart_frame(packet: bytes) -> bytes:
    """Prefix a DLT v1 packet with the 4-byte DLS\\x01 serial header."""
    return DLT_SERIAL_MAGIC + packet


def decode_packet(raw: bytes) -> DltPacket:
    """Decode and validate an AUTOSAR DLT v1 non-verbose packet."""
    if len(raw) < DLT_MIN_PACKET_BYTES or raw[0] != DLT_HTYP_STANDARD:
        raise ProtocolError("packet missing standard DLT v1 header (0x35)")
    _, counter, length, ecu, ticks, msin, argc, app, ctx = PACKET_HEADER.unpack_from(raw, 0)
    sev, expected = msin >> 4, DLT_HEADER_BYTES + 4 + 4 * argc
    if not 1 <= sev < len(SEVERITY_NAMES) or (msin & 0x0F) != 0 or argc > DLT_MAX_ARGUMENTS:
        raise ProtocolError("packet extended header has invalid MSIN or NOAR")
    if length != expected or len(raw) != expected:
        raise ProtocolError(f"packet length {len(raw)}/LEN {length} != expected {expected}")
    msg_id, *args = struct.unpack_from(f"<I{argc}i", raw, DLT_HEADER_BYTES)
    tags = [s.decode("ascii", errors="replace") for s in (ecu, app, ctx)]
    return DltPacket(
        counter, ticks // DLT_TICKS_PER_MS, SEVERITY_NAMES[sev], *tags, msg_id, tuple(args)
    )


def parse_uart_stream(stream: bytes, limit: int | None = None) -> tuple[DltPacket, ...]:
    """Synchronize on DLS\\x01 magic headers in a UART byte stream and decode frames."""
    packets: list[DltPacket] = []
    cursor = 0
    while (found := stream.find(DLT_SERIAL_MAGIC, cursor)) != -1:
        start = found + len(DLT_SERIAL_MAGIC)
        if start + 4 > len(stream):
            raise ProtocolError("truncated UART DLT frame")
        length = (stream[start + 2] << 8) | stream[start + 3]
        if start + length > len(stream):
            raise ProtocolError("truncated UART DLT frame")
        packets.append(decode_packet(stream[start : start + length]))
        cursor = start + length
        if limit is not None and len(packets) >= limit:
            break
    if not packets:
        raise ProtocolError("no DLT serial frames (DLS\\x01) found in UART stream")
    return tuple(packets)


def _unpack_ring_header(raw: bytes) -> tuple[int, int, int, int, int, int]:
    writes, overwrites, cap, head, tail, count = struct.unpack_from("<IIBBBB", raw, 0)
    if not (0 < cap <= DLT_RINGBUFFER_MAX_SLOTS and max(head, tail) < cap and count <= cap):
        raise ProtocolError("SRAM dlt_ringbuffer header fields out of bounds")
    return writes, overwrites, cap, head, tail, count


def unpack_ringbuffer(words: Sequence[int]) -> RingbufferState:
    """Reconstruct a dlt_ringbuffer and its chronological packets from 363 32-bit words."""
    if len(words) != DLT_RINGBUFFER_TOTAL_WORDS:
        raise ProtocolError(f"expected {DLT_RINGBUFFER_TOTAL_WORDS} words, got {len(words)}")
    raw = b"".join(struct.pack("<I", w & 0xFFFFFFFF) for w in words)
    writes, overwrites, capacity, head, tail, count = _unpack_ring_header(raw)
    packets: list[DltPacket] = []
    for step in range(count):
        slot = (head + step) % capacity
        length, offset = raw[12 + slot], 44 + slot * DLT_RINGBUFFER_SLOT_BYTES
        if not 0 < length <= DLT_RINGBUFFER_SLOT_BYTES:
            raise ProtocolError(f"ringbuffer slot {slot} has invalid length {length}")
        packets.append(decode_packet(raw[offset : offset + length]))
    return RingbufferState(writes, overwrites, capacity, head, tail, count, tuple(packets))


def plan_ringbuffer_push(
    header_words: Sequence[int], packet: bytes, base_address: int
) -> tuple[tuple[int, int], ...]:
    """Compute (address, u32) writes to push packet into an SRAM dlt_ringbuffer."""
    if (
        len(header_words) != DLT_RINGBUFFER_HEADER_WORDS
        or not 0 < len(packet) <= DLT_RINGBUFFER_SLOT_BYTES
    ):
        raise ValueError("invalid header_words or packet length for SRAM ringbuffer push")
    raw = bytearray(b"".join(struct.pack("<I", w & 0xFFFFFFFF) for w in header_words))
    writes, overwrites, capacity, head, tail, count = _unpack_ring_header(raw)
    padded = packet.ljust(DLT_RINGBUFFER_SLOT_BYTES, b"\x00")
    slot_base = base_address + 44 + tail * 44
    slot_writes = [
        (slot_base + 4 * i, struct.unpack_from("<I", padded, 4 * i)[0]) for i in range(11)
    ]
    raw[12 + tail], len_index, full = len(packet), 3 + (tail // 4), count >= capacity
    new_head, new_count = ((head + 1) % capacity if full else head), (count if full else count + 1)
    new_over = (overwrites + 1) & 0xFFFFFFFF if full else overwrites
    meta = capacity | (new_head << 8) | (((tail + 1) % capacity) << 16) | (new_count << 24)
    len_word = (base_address + 4 * len_index, struct.unpack_from("<I", raw, 4 * len_index)[0])
    hdr_writes = (
        (base_address + 4, new_over),
        (base_address + 8, meta),
        (base_address, (writes + 1) & 0xFFFFFFFF),
    )
    return (*slot_writes, len_word, *hdr_writes)


def parse_service_id(raw_service: str) -> int:
    """Resolve a named service alias (switch-mode, set-flag) or integer literal."""
    cleaned = raw_service.strip().lower()
    service_id = SERVICE_ALIASES[cleaned] if cleaned in SERVICE_ALIASES else int(cleaned, 0)
    if not 0 <= service_id <= 0xFFFFFFFF:
        raise ValueError(f"service_id out of 32-bit range: '{raw_service}'")
    return service_id


def _extract_symtab(raw: bytes) -> tuple[bytes, bytes]:
    if len(raw) < ELF_HEADER.size or raw[:6] != b"\x7fELF\x01\x01":
        raise ValueError("not a 32-bit little-endian ELF image")
    fields = ELF_HEADER.unpack_from(raw)
    shoff, shentsize, shnum = fields[6], fields[11], fields[12]
    if shnum == 0 or shentsize != SECTION_HEADER.size or shoff + shnum * shentsize > len(raw):
        raise ValueError("ELF section header table is missing or truncated")
    sections = [SECTION_HEADER.unpack_from(raw, shoff + i * shentsize) for i in range(shnum)]
    for _, sh_type, _, _, sh_off, sh_size, sh_link, *_ in sections:
        if sh_type == SHT_SYMTAB and 0 <= sh_link < len(sections):
            string_offset, string_size = sections[sh_link][4], sections[sh_link][5]
            return raw[sh_off : sh_off + sh_size], raw[string_offset : string_offset + string_size]
    raise ValueError("ELF image has no SHT_SYMTAB symbol table")


def parse_elf_symbol(raw_elf: bytes, symbol_name: str) -> int:
    """Return the address of a dlt_ringbuffer symbol in a 32-bit little-endian ELF."""
    symtab, strtab = _extract_symtab(raw_elf)
    target = symbol_name.encode("ascii") + b"\x00"
    matches = [
        (addr, size)
        for off in range(0, len(symtab) - (len(symtab) % SYMBOL_ENTRY.size), SYMBOL_ENTRY.size)
        for name_off, addr, size, *_ in (SYMBOL_ENTRY.unpack_from(symtab, off),)
        if addr != 0 and strtab[name_off : name_off + len(target)] == target
    ]
    if len(matches) != 1 or matches[0][1] not in (0, DLT_RINGBUFFER_BYTES):
        raise ValueError(f"symbol '{symbol_name}' missing, ambiguous, or wrong size")
    return matches[0][0]


def trace_sram(
    board_path: Path,
    image_path: Path,
    host: str,
    symbol: str = "trace_ringbuffer",
    runner: CommandRunner = run_ssh_command,
) -> TraceReport:
    """Read and decode an SRAM dlt_ringbuffer via OpenOCD over SSH."""
    board, spec = load_board(board_path), FAMILY_SPECS[load_board(board_path).family]
    ring_address = parse_elf_symbol(image_path.read_bytes(), symbol)
    remote = build_openocd_command(
        spec, board.probe_serial, (f"mdw 0x{ring_address:08x} {DLT_RINGBUFFER_TOTAL_WORDS}",)
    )
    output = run_checked_ssh(runner, build_ssh_argv(host, remote)).decode(errors="replace")
    ring = unpack_ringbuffer(read_ints(output, ring_address, DLT_RINGBUFFER_TOTAL_WORDS))
    return TraceReport(resolve_execution_source(runner), host.strip(), "sram", ring, ring.packets)


def _parse_rpc_response(packets: Sequence[DltPacket]) -> tuple[int, int]:
    responses = [p for p in packets if p.message_id == DLT_RPC_RESPONSE_ID]
    if not responses or len(responses[-1].arguments) < 2:
        raise ProtocolError("target did not emit a valid 0x03ff RPC response packet")
    return responses[-1].arguments[0], responses[-1].arguments[1]


def rpc_sram(
    board_path: Path,
    image_path: Path,
    host: str,
    service_id: int,
    arguments: Sequence[int],
    *,
    wait_ms: int = 50,
    trace_symbol: str = "trace_ringbuffer",
    rpc_symbol: str = "rpc_ringbuffer",
    runner: CommandRunner = run_ssh_command,
) -> RpcReport:
    """Push a DLT RPC request into SRAM rpc_ringbuffer and read the 0x03ff response."""
    if wait_ms < 1:
        raise ValueError("'wait_ms' must be >= 1")
    board, elf_bytes = load_board(board_path), image_path.read_bytes()
    spec = FAMILY_SPECS[board.family]
    trace_addr, rpc_addr = (
        parse_elf_symbol(elf_bytes, trace_symbol),
        parse_elf_symbol(elf_bytes, rpc_symbol),
    )
    pre_command = build_openocd_command(
        spec,
        board.probe_serial,
        (f"mdw 0x{rpc_addr:08x} {DLT_RINGBUFFER_HEADER_WORDS}", f"mdw 0x{trace_addr:08x} 1"),
    )
    pre_out = run_checked_ssh(runner, build_ssh_argv(host, pre_command)).decode(errors="replace")
    rpc_header = read_ints(pre_out, rpc_addr, DLT_RINGBUFFER_HEADER_WORDS)
    before_writes = read_ints(pre_out, trace_addr, 1)[0]
    writes = plan_ringbuffer_push(rpc_header, encode_packet(service_id, arguments), rpc_addr)
    post_actions = (
        *(f"mww 0x{addr:08x} 0x{word:08x}" for addr, word in writes),
        "resume",
        f"sleep {wait_ms}",
        "halt",
        f"mdw 0x{rpc_addr:08x} 3",
        f"mdw 0x{trace_addr:08x} {DLT_RINGBUFFER_TOTAL_WORDS}",
    )
    post_command = build_openocd_command(spec, board.probe_serial, post_actions)
    post_out = run_checked_ssh(runner, build_ssh_argv(host, post_command)).decode(errors="replace")
    inbox_count = (read_ints(post_out, rpc_addr, 3)[2] >> 24) & 0xFF
    ring = unpack_ringbuffer(read_ints(post_out, trace_addr, DLT_RINGBUFFER_TOTAL_WORDS))
    if inbox_count != 0 or ring.write_count <= before_writes:
        raise ProtocolError("target did not consume rpc_ringbuffer within wait_ms")
    status, detail = _parse_rpc_response(
        ring.packets[-min(ring.count, ring.write_count - before_writes) :]
    )
    return RpcReport(
        resolve_execution_source(runner),
        host.strip(),
        "sram",
        service_id,
        DLT_RPC_RESPONSE_ID,
        status,
        detail,
    )


def trace_uart(
    host: str,
    device: str,
    *,
    baud: int = 115200,
    limit: int = 1,
    timeout_ms: int = 1000,
    runner: CommandRunner = run_ssh_command,
) -> TraceReport:
    """Capture and decode DLT v1 serial frames (DLS\\x01) from a remote UART over SSH."""
    if limit < 1:
        raise ValueError("'limit' must be >= 1")
    remote = build_uart_command(device, baud, limit * MAX_FRAME_BYTES, timeout_ms, write=False)
    packets = parse_uart_stream(run_checked_ssh(runner, build_ssh_argv(host, remote)), limit=limit)
    return TraceReport(resolve_execution_source(runner), host.strip(), "uart", None, packets)


def rpc_uart(
    host: str,
    device: str,
    service_id: int,
    arguments: Sequence[int],
    *,
    baud: int = 115200,
    timeout_ms: int = 1000,
    runner: CommandRunner = run_ssh_command,
) -> RpcReport:
    """Send a DLT v1 RPC frame over UART and decode the 0x03ff response frame."""
    frame = encode_uart_frame(encode_packet(service_id, arguments))
    remote = build_uart_command(device, baud, 4 * MAX_FRAME_BYTES, timeout_ms, write=True)
    status, detail = _parse_rpc_response(
        parse_uart_stream(run_checked_ssh(runner, build_ssh_argv(host, remote), frame))
    )
    return RpcReport(
        resolve_execution_source(runner),
        host.strip(),
        "uart",
        service_id,
        DLT_RPC_RESPONSE_ID,
        status,
        detail,
    )
