"""Build minimal ELF32 little-endian images and DLT ringbuffer fixtures in memory for tests."""

from __future__ import annotations

import struct

from embedded_control.loader import check_crc32_mpeg2
from embedded_control.model import (
    DLT_RINGBUFFER_BYTES,
    ELF_HEADER,
    EM_ARM,
    EM_RISCV,
    PROGRAM_HEADER,
    SECTION_HEADER,
    SHT_SYMTAB,
    SYMBOL_ENTRY,
)

THUMB_LOOP = struct.pack("<H", 0xE7FE)
RISCV_LOOP = struct.pack("<I", 0x0000006F)
IMAGE_DEF_BLOCK = struct.pack("<5I", 0xFFFFDED3, 0x10210142, 0x000002FF, 0, 0xAB123579)
DLT_RINGBUFFER_MAX_SLOTS, DLT_RINGBUFFER_SLOT_BYTES = 32, 44


def build_elf(
    machine: int,
    entry: int,
    segments: list[tuple[int, bytes]],
    *,
    elf_class: int = 1,
    e_type: int = 2,
) -> bytes:
    """Return ELF bytes with one PT_LOAD program header per (address, content) segment."""
    offset = ELF_HEADER.size + PROGRAM_HEADER.size * len(segments)
    headers, body = b"", b""
    for address, content in segments:
        size = len(content)
        headers += PROGRAM_HEADER.pack(1, offset + len(body), address, address, size, size, 5, 4)
        body += content
    ident = b"\x7fELF" + bytes([elf_class, 1, 1]) + bytes(9)
    header = ELF_HEADER.pack(
        ident, e_type, machine, 1, entry, ELF_HEADER.size, 0, 0, 52, 32, len(segments), 40, 0, 0
    )
    return header + headers + body


def build_elf_with_symbols(symbols: list[tuple[str, int, int]]) -> bytes:
    """Create a minimal 32-bit little-endian ELF image containing a .symtab and .strtab."""
    strtab = bytearray(b"\x00")
    symtab = bytearray(SYMBOL_ENTRY.pack(0, 0, 0, 0, 0, 0))
    for name, address, size in symbols:
        name_offset = len(strtab)
        strtab.extend(name.encode("ascii") + b"\x00")
        symtab.extend(SYMBOL_ENTRY.pack(name_offset, address, size, 0x11, 0, 1))
    symbol_offset = ELF_HEADER.size
    string_offset = symbol_offset + len(symtab)
    sh_off = string_offset + len(strtab)
    sh_null = SECTION_HEADER.pack(0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    sh_symbol = SECTION_HEADER.pack(0, SHT_SYMTAB, 0, 0, symbol_offset, len(symtab), 2, 0, 4, 16)
    sh_string = SECTION_HEADER.pack(0, 3, 0, 0, string_offset, len(strtab), 0, 0, 1, 0)
    ident = b"\x7fELF\x01\x01\x01" + bytes(9)
    header = ELF_HEADER.pack(
        ident, 2, 40, 1, 0x20000000, 0, sh_off, 0, ELF_HEADER.size, 0, 0, SECTION_HEADER.size, 3, 0
    )
    return header + bytes(symtab) + bytes(strtab) + sh_null + sh_symbol + sh_string


def build_ringbuffer_words(
    packets: list[bytes],
    *,
    capacity: int = DLT_RINGBUFFER_MAX_SLOTS,
    head: int = 0,
    writes: int | None = None,
    overwrites: int = 0,
) -> list[int]:
    """Pack a list of DLT packets into 363 32-bit little-endian SRAM ringbuffer words."""
    count = len(packets)
    tail = (head + count) % capacity
    total_writes = count if writes is None else writes
    raw = bytearray(DLT_RINGBUFFER_BYTES)
    struct.pack_into("<IIBBBB", raw, 0, total_writes, overwrites, capacity, head, tail, count)
    for step, packet in enumerate(packets):
        slot = (head + step) % capacity
        raw[12 + slot] = len(packet)
        offset = 44 + slot * DLT_RINGBUFFER_SLOT_BYTES
        raw[offset : offset + len(packet)] = packet
    return list(struct.unpack("<363I", raw))


def rp2040_boot2(*, corrupt: bool = False) -> bytes:
    """Return a 256-byte boot2 block whose trailing word is the CRC32/MPEG-2 of the rest."""
    boot2_code = bytes(range(252))
    crc = check_crc32_mpeg2(boot2_code) ^ (1 if corrupt else 0)
    return boot2_code + struct.pack("<I", crc)


def rp2040_flash_image(*, corrupt_boot2: bool = False, extra: bytes = b"") -> bytes:
    """Return an rp2040 flash image: boot2 at 0x10000000, vector table at 0x10000100."""
    vectors = struct.pack("<II", 0x20042000, 0x10000109) + THUMB_LOOP + extra
    flash = rp2040_boot2(corrupt=corrupt_boot2) + vectors
    return build_elf(EM_ARM, 0x10000109, [(0x10000000, flash)])


def rp2350_flash_image(*, with_image_def: bool = True) -> bytes:
    """Return an rp2350 flash image: vector table, IMAGE_DEF block, and a loop."""
    block = IMAGE_DEF_BLOCK if with_image_def else bytes(len(IMAGE_DEF_BLOCK))
    flash = struct.pack("<II", 0x20082000, 0x1000001D) + block + THUMB_LOOP
    return build_elf(EM_ARM, 0x1000001D, [(0x10000000, flash)])


def arm_sram_image(stack_pointer: int = 0x20042000) -> bytes:
    """Return a Cortex-M SRAM image: vector table at 0x20000000, loop at 0x20000008."""
    sram = struct.pack("<II", stack_pointer, 0x20000009) + THUMB_LOOP
    return build_elf(EM_ARM, 0x20000009, [(0x20000000, sram)])


def riscv_sram_image() -> bytes:
    """Return an esp32c6 SRAM image: a single loop instruction at 0x40800000."""
    return build_elf(EM_RISCV, 0x40800000, [(0x40800000, RISCV_LOOP)])
