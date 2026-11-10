"""Validate untracked board cache (boards/*.toml), OpenOCD configs, quirks, and live OpenOCD E2E."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
BOARD_PATHS = sorted((REPO / "boards").glob("*.toml"))
LIVE_BOARD_PATHS = BOARD_PATHS or [REPO / "boards" / "MISSING.toml"]
REQUIRED_BOARD_KEYS = {
    "measured_at",
    "host",
    "family",
    "variant",
    "probe_serial",
    "uart_device",
}
ALLOWED_BOARD_KEYS = REQUIRED_BOARD_KEYS | {"recovery_uart_device"}
ISO_UTC_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
VARIANT_NAME = re.compile(r"[a-z0-9]+_[a-z0-9_]+\Z")
HOST_NAME = re.compile(r"[a-z0-9][a-z0-9.-]*\Z")
DOC_PATHS = (
    REPO / "AGENTS.md",
    REPO / "README.md",
    REPO / ".agents/skills/embedded-control/SKILL.md",
    *sorted((REPO / "quirks").glob("*.md")),
)
FORBIDDEN_DOC_TOKENS = (
    "riscv32-esp-elf",
    "tools/dlt_codec.py",
    "[[tasks]]",
    "[[signals]]",
)
EXPECTED_FAMILY_PROVENANCE = {
    "rp2040": (
        "0x10002927",
        "0x0bc12477",
        "0x4001c000",
        "GPIO25",
        "WL_GPIO0",
        "QSPI_SS_N",
        "openocd/cortex-m-sram.cfg",
        "Open On-Chip Debugger 0.12.0",
        "binutils-arm-none-eabi",
    ),
    "rp2350": (
        "0x20004927",
        "0x4c013477",
        "0x40038000",
        "GPIO25",
        "WL_GPIO0",
        "QSPI_SS_N",
        "openocd/cortex-m-sram.cfg",
        "Open On-Chip Debugger 0.12.0+dev-gcf9c0b4",
        "cf9c0b41cd5c45b2faf01b4fd1186f160342b7b7",
        "binutils-arm-none-eabi",
    ),
    "esp32c6": (
        "0x19080000",
        "0x18080000",
        "0x0000dc25",
        "0x164046",
        "0x1740c8",
        "0x174020",
        "0x60090000",
        "0x60091000",
        "GPIO8",
        "GPIO9",
        "WS2812",
        "openocd/esp32c6-quirks.cfg",
        "Open On-Chip Debugger v0.12.0-esp32-20260831",
        "89dcf8efc32296fa5c1f1cfb0268b82a2f14ce9b9cdcf76e817c51365aee6e5a",
        "binutils-riscv64-unknown-elf",
        "riscv64-unknown-elf-readelf",
    ),
}
EXPECTED_VARIANT_PROVENANCE: dict[str, tuple[str, ...]] = {
    "rp2040_pico": ("Open On-Chip Debugger 0.12.0", "0x0bc12477", "10002927"),
    "rp2040_pico_w": ("Open On-Chip Debugger 0.12.0", "0x0bc12477", "10002927"),
    "rp2350_pico2": (
        "Open On-Chip Debugger 0.12.0+dev-gcf9c0b4",
        "0x4c013477",
        "20004927",
    ),
    "rp2350_pico2_w": (
        "Open On-Chip Debugger 0.12.0+dev-gcf9c0b4",
        "0x4c013477",
        "20004927",
    ),
    "esp32c6_fh4": (
        "Open On-Chip Debugger v0.12.0-esp32-20260831",
        "0x0000dc25",
        "19080000 00000029",
        "02206110",
    ),
    "esp32c6_qfn40": (
        "Open On-Chip Debugger v0.12.0-esp32-20260831",
        "0x0000dc25",
        "18080000 00000000",
        "02206110",
    ),
}
EXPECTED_ESP32C6_FLASH_RDIDS: dict[str, tuple[str, ...]] = {
    "esp32c6_fh4": ("RDID=0x164046",),
    "esp32c6_qfn40": ("RDID=0x1740c8", "RDID=0x174020"),
}


def _live_board_id(path: Path) -> str:
    if not path.is_file():
        return path.stem
    host = tomllib.loads(path.read_text(encoding="utf-8"))["board"]["host"]
    return f"{host}:{path.stem}"


def _validate_board_doc(
    stem: str,
    doc: dict,
    doc_texts: dict[Path, str],
    seen_serials: set[str],
    seen_uarts: set[str],
) -> None:
    assert set(doc) == {"board"}
    board = doc["board"]
    assert REQUIRED_BOARD_KEYS <= set(board) <= ALLOWED_BOARD_KEYS
    measured_at = board["measured_at"]
    assert isinstance(measured_at, str) and ISO_UTC_RE.match(measured_at)
    parsed_ts = datetime.fromisoformat(measured_at)
    assert parsed_ts.tzinfo == UTC
    host = board["host"]
    assert HOST_NAME.match(host)
    assert board["uart_device"].startswith("/dev/serial/by-id/")
    family = board["family"]
    assert family in EXPECTED_FAMILY_PROVENANCE
    variant = board["variant"]
    assert VARIANT_NAME.match(variant)
    assert variant.startswith(f"{family}_")
    assert variant in EXPECTED_VARIANT_PROVENANCE
    assert stem == f"{variant}-{board['probe_serial']}"
    host_literals = (f"ssh {host}", f'"{host}"', f"`{host}`")
    for doc_path, doc_text in doc_texts.items():
        assert board["probe_serial"] not in doc_text, f"serial leaked into {doc_path.name}"
        assert board["uart_device"] not in doc_text, f"uart leaked into {doc_path.name}"
        for lit in host_literals:
            assert lit not in doc_text, f"host {lit!r} leaked into {doc_path.name}"

    assert board["probe_serial"] not in seen_serials
    seen_serials.add(board["probe_serial"])
    assert board["uart_device"] not in seen_uarts
    seen_uarts.add(board["uart_device"])

    if family == "esp32c6":
        recovery = board["recovery_uart_device"]
        assert recovery.startswith("/dev/serial/by-id/")
        assert recovery not in seen_uarts
        seen_uarts.add(recovery)
    else:
        assert "recovery_uart_device" not in board


def test_boards_are_untracked_and_gitignored() -> None:
    ignore_check = subprocess.run(
        ["git", "check-ignore", "-q", "boards/rp2040_pico-EXAMPLE.toml"],
        cwd=REPO,
        check=False,
    )
    assert ignore_check.returncode == 0, "boards/*.toml must be ignored by .gitignore"
    tracked = subprocess.run(
        ["git", "ls-files", "boards/*.toml"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    )
    assert tracked.stdout.strip() == "", (
        f"boards/*.toml must not be tracked in git: {tracked.stdout}"
    )


def test_board_manifests_are_valid() -> None:
    agents_text = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    assert "DO NOT ASSUME, MEASURE FACTS" in agents_text
    assert "Live silicon is the only source of truth." in agents_text
    assert "boards/<variant>-<probe_serial>.toml" in agents_text
    assert "measured_at" in agents_text
    assert "~/.ssh/config" in agents_text
    doc_texts = {p: p.read_text(encoding="utf-8") for p in DOC_PATHS}

    synthetic_docs = (
        (
            "rp2040_pico-SYNTHETIC_SERIAL_01",
            {
                "board": {
                    "measured_at": "2026-11-10T20:00:00Z",
                    "host": "lab",
                    "family": "rp2040",
                    "variant": "rp2040_pico",
                    "probe_serial": "SYNTHETIC_SERIAL_01",
                    "uart_device": "/dev/serial/by-id/usb-Synthetic_Probe_SYNTHETIC_SERIAL_01-if01",
                }
            },
        ),
        (
            "esp32c6_fh4-AA:BB:CC:DD:EE:FF",
            {
                "board": {
                    "measured_at": "2026-11-10T20:00:00Z",
                    "host": "lab-esp-01",
                    "family": "esp32c6",
                    "variant": "esp32c6_fh4",
                    "probe_serial": "AA:BB:CC:DD:EE:FF",
                    "uart_device": "/dev/serial/by-id/usb-Synthetic_JTAG_AA:BB:CC:DD:EE:FF-if00",
                    "recovery_uart_device": (
                        "/dev/serial/by-id/usb-Synthetic_CP2102N_0001-if00-port0"
                    ),
                }
            },
        ),
    )
    synth_serials: set[str] = set()
    synth_uarts: set[str] = set()
    for stem, synthetic_doc in synthetic_docs:
        _validate_board_doc(stem, synthetic_doc, doc_texts, synth_serials, synth_uarts)

    seen_serials: set[str] = set()
    seen_uarts: set[str] = set()
    for path in BOARD_PATHS:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
        _validate_board_doc(path.stem, doc, doc_texts, seen_serials, seen_uarts)


def test_openocd_configs_and_quirks_exist() -> None:
    sram_cfg = (REPO / "openocd" / "cortex-m-sram.cfg").read_text(encoding="utf-8")
    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    for cfg in (sram_cfg, esp_cfg):
        for ch in ("$", "'", '"', "`"):
            assert ch not in cfg, f"unsafe shell character {ch!r} in OpenOCD cfg"
        assert cfg.count("{") == cfg.count("}") > 0
        assert cfg.count("[") == cfg.count("]") > 0
    assert "proc sram_boot_cortex_m" in sram_cfg
    assert "wdog_clear_val 0x40000000" in sram_cfg
    assert "esp32c6 configure -event examine-start" in esp_cfg
    assert "0x5800001c02" in esp_cfg
    assert "esp32c6 configure -event examine-end" in esp_cfg
    assert "riscv dmi_write 0x16 0x700" in esp_cfg
    assert "esp32c6 configure -event gdb-attach" in esp_cfg
    assert "proc sram_boot_esp32c6" in esp_cfg
    for family, required_tokens in EXPECTED_FAMILY_PROVENANCE.items():
        text = (REPO / "quirks" / f"{family}.md").read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_DOC_TOKENS:
            assert forbidden not in text
        for token in required_tokens:
            assert token in text
        assert "set remotetimeout 10" in text
        assert "stty 115200 raw -echo -hupcl" in text
        assert "flock -w 10" in text
    esp_quirks = (REPO / "quirks" / "esp32c6.md").read_text(encoding="utf-8")
    assert "os.O_NONBLOCK" in esp_quirks
    assert "0x600b0844" in esp_quirks
    assert "0x60003028" in esp_quirks
    assert "0x60003058" in esp_quirks
    assert "set arch riscv:rv32" in esp_quirks
    assert "gdb port pipe; gdb memory_map disable; log_output /dev/null" in esp_quirks
    for doc_path in DOC_PATHS:
        doc_text = doc_path.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_DOC_TOKENS:
            assert forbidden not in doc_text, f"{forbidden!r} found in {doc_path.name}"
    for variant in EXPECTED_VARIANT_PROVENANCE:
        family = variant.split("_", 1)[0]
        assert variant in (REPO / "quirks" / f"{family}.md").read_text(encoding="utf-8")


def _live_openocd_cmd(family: str, serial: str) -> str:
    sram_cfg = (REPO / "openocd" / "cortex-m-sram.cfg").read_text(encoding="utf-8")
    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    lock = f"flock -w 10 '/tmp/probe-{serial}.lock'"
    if family == "rp2040":
        return (
            f"{lock} openocd -c 'adapter serial {serial}' -f interface/cmsis-dap.cfg "
            f"-c 'transport select swd' -c 'set USE_CORE 0' -c 'adapter speed 5000' "
            f"-f target/rp2040.cfg -c '{sram_cfg}' "
            f"-c 'init; halt; echo [mdw 0x40000000 2]; resume; shutdown'"
        )
    if family == "rp2350":
        return (
            f"{lock} openocd-rpi -c 'adapter serial {serial}' -f interface/cmsis-dap.cfg "
            f"-c 'transport select swd' -c 'set USE_CORE 0' -f target/rp2350.cfg "
            f"-c 'adapter speed 5000' -c '{sram_cfg}' "
            f"-c 'init; halt; echo [mdw 0x40000000 2]; resume; shutdown'"
        )
    return (
        f"{lock} openocd-esp32 -c 'adapter serial {serial}' -f board/esp32c6-builtin.cfg "
        f"-c '{esp_cfg}' -c '"
        "init; halt; "
        "set a0_orig [lindex [reg a0] end]; reg a0 0xdeadbeef; "
        "esp32c6 arp_examine; halt; "
        "echo A0=[lindex [reg a0] end]; reg a0 [set a0_orig]; "
        "echo [mdw 0x600b0844 2]; "
        "echo [mdw 0x600b0850 2]; "
        "echo [mdw 0x600953fc 1]; "
        "set c1 [mrw 0x60003008]; set u1 [mrw 0x60003018]; set u2 [mrw 0x60003020]; "
        "set d1 [mrw 0x60003028]; set w0 [mrw 0x60003058]; "
        "mww 0x60003008 0; mww 0x60003028 23; "
        "mww 0x60003018 0x90000000; mww 0x60003020 0x7000009f; "
        "mww 0x60003058 0; mww 0x60003000 0x40000; sleep 10; "
        'echo [format "RDID=0x%06x" [expr {[mrw 0x60003058] & 0xffffff}]]; '
        "mww 0x60003008 [set c1]; mww 0x60003018 [set u1]; mww 0x60003020 [set u2]; "
        "mww 0x60003028 [set d1]; mww 0x60003058 [set w0]; "
        "resume; shutdown'"
    )


@pytest.mark.skipif(os.environ.get("HW_LIVE") != "1", reason="set HW_LIVE=1 for live hardware E2E")
@pytest.mark.parametrize("path", LIVE_BOARD_PATHS, ids=_live_board_id)
def test_live_e2e_devices_and_openocd(path: Path) -> None:
    assert path.is_file(), "No untracked boards/*.toml cache files found for HW_LIVE=1 verification"
    board = tomllib.loads(path.read_text(encoding="utf-8"))["board"]
    host = board["host"]
    family = board["family"]
    variant = board["variant"]
    serial = board["probe_serial"]
    devs = [board["uart_device"]]
    if "recovery_uart_device" in board:
        devs.append(board["recovery_uart_device"])
    dev_check = " && ".join(f'test -c "{d}" -a -r "{d}" -a -w "{d}"' for d in devs)
    cmd = f"{dev_check} && {_live_openocd_cmd(family, serial)}"
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", host, cmd],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"{host} ({serial}) failed (rc={proc.returncode}):\n{out}"
    for expected_token in EXPECTED_VARIANT_PROVENANCE[variant]:
        assert expected_token in out, f"{serial} ({variant}) missing {expected_token!r} in:\n{out}"
    if family == "esp32c6":
        octets = [part.lower() for part in serial.split(":")]
        efuse_mac_words = f"{''.join(octets[2:])} fffe{''.join(octets[:2])}"
        assert efuse_mac_words in out, f"{serial} eFuse MAC mismatch ({efuse_mac_words!r}):\n{out}"
        assert any(rdid in out for rdid in EXPECTED_ESP32C6_FLASH_RDIDS[variant]), (
            f"{serial} ({variant}) missing expected flash RDID in:\n{out}"
        )
        assert "A0=0xdeadbeef" in out, f"{serial} failed to preserve a0 across arp_examine:\n{out}"
    assert "Execution of event examine-" not in out
