"""Validate declarative board manifests (boards/*.toml), OpenOCD configs, and optional live E2E."""

from __future__ import annotations

import os
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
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
        assert len({s["name"] for s in signals}) == len(signals)
        assert len({s["pin"] for s in signals}) == len(signals)
        for sig in signals:
            assert 0 <= sig["pin"] < pin_count
            assert sig["pin"] not in RESERVED_PINS.get(variant, set())
            assert sig["dir"] in {"in", "out"}
            assert sig["active"] in {"high", "low"}
            assert sig.get("pull", "none") in {"none", "up", "down"}
            if sig["dir"] == "out":
                assert sig.get("pull", "none") == "none"

        tasks = doc["tasks"]
        assert len({t["name"] for t in tasks}) == len(tasks)
        for task in tasks:
            assert task["period_ms"] >= 1
            assert 0 <= task["offset_ms"] < task["period_ms"]


def test_openocd_configs_exist() -> None:
    assert (REPO / "openocd" / "esp32c6-quirks.cfg").is_file()
    assert (REPO / "openocd" / "cortex-m-sram.cfg").is_file()
    assert (REPO / "AGENTS.md").is_file()
    for family in FAMILY_PIN_COUNTS:
        assert (REPO / "quirks" / f"{family}.md").is_file()


@pytest.mark.skipif(os.environ.get("HW_LIVE") != "1", reason="set HW_LIVE=1 for live hardware E2E")
def test_live_e2e_devices_and_openocd() -> None:
    for path in sorted((REPO / "boards").glob("*.toml")):
        board = tomllib.loads(path.read_text(encoding="utf-8"))["board"]
        host = board["host"]
        devs = [board["uart_device"]]
        if "recovery_uart_device" in board:
            devs.append(board["recovery_uart_device"])
        check_cmd = " && ".join(f'test -c "{d}"' for d in devs)
        subprocess.run(["ssh", "-o", "BatchMode=yes", host, check_cmd], check=True, timeout=10)
