"""Validate declarative board manifests (boards/*.toml), OpenOCD configs, and live OpenOCD E2E."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
MAX_TASKS = 8
FAMILY_PIN_COUNTS = {"rp2040": 30, "rp2350": 30, "esp32c6": 31}
VARIANT_FAMILIES = {"pico": "rp2040", "pico_w": "rp2040", "pico2": "rp2350", "pico2_w": "rp2350"}
RESERVED_PINS = {
    "pico": {23, 24, 29},
    "pico_w": {23, 24, 25, 29},
    "pico2": {23, 24, 29},
    "pico2_w": {23, 24, 25, 29},
}
REQUIRED_BOARD_KEYS = {"name", "host", "family", "probe_serial", "uart_device"}
ALLOWED_BOARD_KEYS = REQUIRED_BOARD_KEYS | {"variant", "recovery_uart_device"}
SIGNAL_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")
TASK_NAME = re.compile(r"[a-z][a-z0-9_]*\Z")
EXPECTED_PROVENANCE = {
    "rp2040": ("0x10002927", "0x0bc12477", "0x4001c000", "openocd/cortex-m-sram.cfg"),
    "rp2350": ("0x20004927", "0x4c013477", "0x40038000", "openocd/cortex-m-sram.cfg"),
    "esp32c6": ("0x19080000", "0x0000dc25", "0x60090000", "openocd/esp32c6-quirks.cfg"),
}


def _check_signal(sig: dict, pin_count: int, variant: str) -> None:
    assert SIGNAL_NAME.match(sig["name"])
    assert 0 <= sig["pin"] < pin_count
    assert sig["pin"] not in RESERVED_PINS.get(variant, set())
    assert sig["dir"] in {"in", "out"}
    assert sig["active"] in {"high", "low"}
    assert sig.get("pull", "none") in {"none", "up", "down"}
    if sig["dir"] == "out":
        assert sig.get("pull", "none") == "none"


def test_board_manifests_are_valid() -> None:
    paths = sorted((REPO / "boards").glob("*.toml"))
    assert len(paths) == 6
    for path in paths:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
        board = doc["board"]
        assert REQUIRED_BOARD_KEYS <= set(board) <= ALLOWED_BOARD_KEYS
        assert board["name"] == path.stem == board["probe_serial"]
        assert board["host"] in {"lab-host-01", "lab-host-02"}
        assert board["uart_device"].startswith("/dev/serial/by-id/")
        family = board["family"]
        pin_count = FAMILY_PIN_COUNTS[family]
        variant = board.get("variant", "")
        if variant:
            assert VARIANT_FAMILIES[variant] == family
        if family == "esp32c6":
            assert board["recovery_uart_device"].startswith("/dev/serial/by-id/")

        signals = doc["signals"]
        assert 1 <= len(signals) <= pin_count
        assert len({s["name"] for s in signals}) == len(signals)
        assert len({s["pin"] for s in signals}) == len(signals)
        for sig in signals:
            _check_signal(sig, pin_count, variant)

        tasks = doc["tasks"]
        assert 1 <= len(tasks) <= MAX_TASKS
        assert len({t["name"] for t in tasks}) == len(tasks)
        for task in tasks:
            assert TASK_NAME.match(task["name"])
            assert task["period_ms"] >= 1
            assert 0 <= task["offset_ms"] < task["period_ms"]


def test_openocd_configs_exist() -> None:
    sram_cfg = (REPO / "openocd" / "cortex-m-sram.cfg").read_text(encoding="utf-8")
    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    for cfg in (sram_cfg, esp_cfg):
        assert "$" not in cfg
        assert cfg.count("{") == cfg.count("}") > 0
        assert cfg.count("[") == cfg.count("]") > 0
    assert "proc sram_boot_cortex_m" in sram_cfg
    assert "esp32c6 configure -event examine-start" in esp_cfg
    assert "esp32c6 configure -event examine-end" in esp_cfg
    assert "proc sram_boot_esp32c6" in esp_cfg
    assert (REPO / "AGENTS.md").is_file()
    for family, required_tokens in EXPECTED_PROVENANCE.items():
        text = (REPO / "quirks" / f"{family}.md").read_text(encoding="utf-8")
        for token in (*required_tokens, "tools/dlt_codec.py"):
            assert token in text


def _live_openocd_cmd(family: str, serial: str) -> str:
    sram_cfg = (REPO / "openocd" / "cortex-m-sram.cfg").read_text(encoding="utf-8")
    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    if family == "rp2040":
        return (
            f"openocd -c 'adapter serial {serial}' -f interface/cmsis-dap.cfg "
            f"-c 'transport select swd' -c 'set USE_CORE 0' -c 'adapter speed 5000' "
            f"-f target/rp2040.cfg -c '{sram_cfg}' -c 'init; halt; reg pc; resume; shutdown'"
        )
    if family == "rp2350":
        return (
            f"openocd-rpi -c 'adapter serial {serial}' -f interface/cmsis-dap.cfg "
            f"-c 'transport select swd' -c 'set USE_CORE 0' -f target/rp2350.cfg "
            f"-c 'adapter speed 5000' -c '{sram_cfg}' -c 'init; halt; reg pc; resume; shutdown'"
        )
    return (
        f"openocd-esp32 -c 'adapter serial {serial}' -f board/esp32c6-builtin.cfg "
        f"-c '{esp_cfg}' -c 'init; halt; reg pc; reg a0; resume; shutdown'"
    )


@pytest.mark.skipif(os.environ.get("HW_LIVE") != "1", reason="set HW_LIVE=1 for live hardware E2E")
def test_live_e2e_devices_and_openocd() -> None:
    for path in sorted((REPO / "boards").glob("*.toml")):
        board = tomllib.loads(path.read_text(encoding="utf-8"))["board"]
        host, family, serial = board["host"], board["family"], board["probe_serial"]
        devs = [board["uart_device"]]
        if "recovery_uart_device" in board:
            devs.append(board["recovery_uart_device"])
        dev_check = " && ".join(f'test -c "{d}"' for d in devs)
        cmd = f"{dev_check} && {_live_openocd_cmd(family, serial)}"
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", host, cmd],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
        )
        out = proc.stdout + proc.stderr
        assert EXPECTED_PROVENANCE[family][1] in out
        assert "Execution of event examine-" not in out
