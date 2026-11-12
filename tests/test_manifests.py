"""Validate literate quirks/*.md specs & recipes, OpenOCD configs, board cache, and live E2E."""

from __future__ import annotations

import os
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
QUIRK_PATHS = sorted((REPO / "quirks").glob("*.md"))
OPENOCD_PATHS = sorted((REPO / "openocd").glob("*.cfg"))
BOARD_PATHS = sorted((REPO / "boards").glob("*.toml"))
LIVE_BOARD_PATHS = BOARD_PATHS or [REPO / "boards" / "MISSING.toml"]
DOC_PATHS = (
    REPO / "AGENTS.md",
    REPO / "SETUP.md",
    REPO / "README.md",
    REPO / ".agents/skills/embedded-control/SKILL.md",
    *QUIRK_PATHS,
)

REQUIRED_BOARD_KEYS = {"measured_at", "host", "family", "variant", "probe_serial", "uart_device"}
ALLOWED_BOARD_KEYS = REQUIRED_BOARD_KEYS | {"recovery_uart_device"}
REQUIRED_FAMILY_KEYS = {
    "name",
    "arch",
    "elf_machine",
    "transport",
    "debug_id",
    "silicon_id",
    "breakpoints",
    "watchpoints",
    "openocd_bin",
    "openocd_version",
    "quirks_cfg",
    "gdb_cmd_style",
    "readelf_bin",
}
REQUIRED_MEMORY_KEYS = {
    "flash_base",
    "flash_boot_rule",
    "sram_base",
    "sram_end",
    "gpio_pads_base",
    "gpio_io_base",
    "gpio_count",
}
REQUIRED_VARIANT_KEYS = {"flash_bytes", "reserved_pins", "pcb_peripherals", "live_tokens"}
BASE_RECIPES = {"inspect-elf", "flash", "sram-boot", "gdb-probe", "uart-capture", "measure"}

ISO_UTC_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
VARIANT_NAME_RE = re.compile(r"[a-z0-9]+_[a-z0-9_]+\Z")
HOST_NAME_RE = re.compile(r"[a-z0-9][a-z0-9.-]*\Z")
SERIAL_RE = re.compile(r"[A-Za-z0-9:_-]+\Z")
UART_DEV_RE = re.compile(r"/dev/serial/by-id/[A-Za-z0-9._:-]+\Z")
TOML_BLOCK_RE = re.compile(r"^```toml\n(.*?)\n```", re.MULTILINE | re.DOTALL)
BASH_BLOCK_RE = re.compile(r"^```bash\n(.*?)\n```", re.MULTILINE | re.DOTALL)
RECIPE_HEADER_RE = re.compile(r"\A# recipe: ([a-z0-9-]+)\n(.+)\Z", re.DOTALL)
TCL_PROC_DEF_RE = re.compile(r"^proc\s+([a-zA-Z0-9_]+)\s+", re.MULTILINE)
TCL_PROC_CALL_RE = re.compile(r"\b((?:sram_boot|measure)_[a-z0-9_]+)\b")

FORBIDDEN_DOC_TOKENS = ("riscv32-esp-elf", "tools/dlt_codec.py", "[[tasks]]", "[[signals]]")
LEAK_PATTERNS = (
    re.compile(r"\bemb-srv-\d+\b"),
    re.compile(r"/dev/serial/by-id/usb-[A-Za-z0-9._:-]+-if\d+"),
    re.compile(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b"),
    re.compile(r"\bE66[0-9A-F]{13}\b"),
)


def _parse_quirk_file(path: Path) -> tuple[dict, dict[str, str]]:
    text = path.read_text(encoding="utf-8")
    toml_blocks = TOML_BLOCK_RE.findall(text)
    assert len(toml_blocks) == 1, f"{path.name} must have exactly 1 ```toml spec block"
    spec = tomllib.loads(toml_blocks[0])

    bash_blocks = BASH_BLOCK_RE.findall(text)
    assert bash_blocks, f"{path.name} must contain ```bash recipe blocks"
    recipes: dict[str, str] = {}
    for block in bash_blocks:
        match = RECIPE_HEADER_RE.match(block)
        assert match, f"Untagged ```bash block in {path.name}: must start with '# recipe: <id>'"
        recipe_id, body = match.groups()
        assert recipe_id not in recipes, f"Duplicate recipe {recipe_id!r} in {path.name}"
        recipes[recipe_id] = body
    return spec, recipes


def _load_all_quirks() -> dict[str, tuple[dict, dict[str, str]]]:
    loaded: dict[str, tuple[dict, dict[str, str]]] = {}
    for path in QUIRK_PATHS:
        spec, recipes = _parse_quirk_file(path)
        family = spec["family"]["name"]
        assert family == path.stem
        loaded[family] = (spec, recipes)
    assert set(loaded) == {"rp2040", "rp2350", "esp32c6"}
    return loaded


def _render_recipe(cmd: str, board: dict[str, str]) -> str:
    rendered = (
        cmd.replace("<host>", board["host"])
        .replace("<probe_serial>", board["probe_serial"])
        .replace("<uart_device>", board["uart_device"])
        .replace("<repo>", str(REPO))
    )
    if "recovery_uart_device" in board:
        rendered = rendered.replace("<recovery_uart_device>", board["recovery_uart_device"])
    return rendered


def _live_board_id(path: Path) -> str:
    if not path.is_file():
        return path.stem
    host = tomllib.loads(path.read_text(encoding="utf-8"))["board"]["host"]
    return f"{host}:{path.stem}"


def _validate_family_spec(family: str, spec: dict) -> None:
    assert set(spec) == {"family", "memory", "variants"}
    fam = spec["family"]
    assert set(fam) >= REQUIRED_FAMILY_KEYS
    assert fam["gdb_cmd_style"] in {"underscore", "subcommand"}
    assert (REPO / fam["quirks_cfg"]).is_file()
    mem = spec["memory"]
    assert set(mem) >= REQUIRED_MEMORY_KEYS
    assert mem["sram_base"] < mem["sram_end"]

    variants = spec["variants"]
    assert len(variants) >= 2
    token_sets: list[tuple[str, ...]] = []
    for vname, vspec in variants.items():
        assert VARIANT_NAME_RE.match(vname) and vname.startswith(f"{family}_")
        assert set(vspec) >= REQUIRED_VARIANT_KEYS
        tokens = tuple(vspec["live_tokens"])
        assert tokens not in token_sets, f"{vname} live_tokens identical to sibling variant"
        token_sets.append(tokens)
        if family == "esp32c6":
            assert vspec.get("flash_rdids"), f"{vname} missing flash_rdids"


def _validate_family_recipes(
    family: str,
    fam_spec: dict,
    recipes: dict[str, str],
    cfg_procs: dict[str, set[str]],
) -> None:
    expected = BASE_RECIPES | ({"recover-reset"} if family == "esp32c6" else set())
    assert set(recipes) == expected, f"{family} recipes mismatch: {set(recipes)} != {expected}"
    synth_board = {
        "host": "lab-host",
        "probe_serial": "AA:BB:CC:DD:EE:FF" if family == "esp32c6" else "SYNTH01",
        "uart_device": "/dev/serial/by-id/usb-Synth_UART-if00",
        "recovery_uart_device": "/dev/serial/by-id/usb-Synth_CP2102N-if00-port0",
    }
    for rid, raw_cmd in recipes.items():
        assert "openocd/" not in raw_cmd.replace("<repo>/openocd/", ""), (
            f"{family}:{rid} must qualify openocd/ with <repo>/openocd/"
        )
        rendered = _render_recipe(raw_cmd, synth_board)
        assert "<" not in rendered or " < " in rendered, f"Unresolved placeholder in {family}:{rid}"
        syntax = subprocess.run(["bash", "-n", "-c", rendered], capture_output=True, text=True)
        assert syntax.returncode == 0, f"bash -n failed for {family}:{rid}:\n{syntax.stderr}"
        if rid != "inspect-elf":
            assert "flock -w 10" in raw_cmd, f"{family}:{rid} missing flock"
        for proc_call in TCL_PROC_CALL_RE.findall(raw_cmd):
            assert proc_call in cfg_procs[fam_spec["quirks_cfg"]], (
                f"{family}:{rid} calls undefined Tcl proc {proc_call!r}"
            )

    _validate_debugger_and_serial_invariants(family, fam_spec, recipes)


def _validate_debugger_and_serial_invariants(
    family: str, fam_spec: dict, recipes: dict[str, str]
) -> None:
    oocd = fam_spec["openocd_bin"]
    for rid in ("flash", "sram-boot", "gdb-probe", "measure"):
        assert oocd in recipes[rid], f"{family}:{rid} must invoke {oocd}"
        if family == "rp2350":
            assert recipes[rid].index("target/rp2350.cfg") < recipes[rid].index(
                "adapter speed 5000"
            )

    gdb_cmd = recipes["gdb-probe"]
    expected_prefix = (
        "gdb_port pipe; gdb_memory_map disable; log_output /dev/null"
        if fam_spec["gdb_cmd_style"] == "underscore"
        else "gdb port pipe; gdb memory_map disable; log_output /dev/null"
    )
    assert expected_prefix in gdb_cmd
    assert gdb_cmd.index("log_output /dev/null") < gdb_cmd.index("adapter serial")
    assert "set remotetimeout 10" in gdb_cmd and "monitor resume" in gdb_cmd
    assert "stty 115200 raw -echo -hupcl" in recipes["uart-capture"]
    if family == "esp32c6":
        rst = recipes["recover-reset"]
        assert "os.O_NONBLOCK" in rst
        assert rst.index("TIOCMBIC, dtr") < rst.index("TIOCMBIS, rts")


def _validate_board_doc(
    stem: str,
    doc: dict,
    quirks: dict[str, tuple[dict, dict[str, str]]],
    doc_texts: dict[Path, str],
    seen_serials: set[str],
    seen_host_uarts: set[tuple[str, str]],
) -> None:
    assert set(doc) == {"board"}
    board = doc["board"]
    assert REQUIRED_BOARD_KEYS <= set(board) <= ALLOWED_BOARD_KEYS
    measured_at = board["measured_at"]
    assert isinstance(measured_at, str) and ISO_UTC_RE.match(measured_at)
    parsed_ts = datetime.fromisoformat(measured_at)
    assert parsed_ts.tzinfo == UTC and parsed_ts <= datetime.now(UTC)

    host = board["host"]
    serial = board["probe_serial"]
    uart = board["uart_device"]
    family = board["family"]
    variant = board["variant"]
    assert HOST_NAME_RE.match(host)
    assert SERIAL_RE.match(serial)
    assert UART_DEV_RE.match(uart)
    assert family in quirks
    assert variant in quirks[family][0]["variants"]
    assert stem == f"{variant}-{serial}"

    for doc_path, doc_text in doc_texts.items():
        assert serial not in doc_text, f"serial leaked into {doc_path.name}"
        assert uart not in doc_text, f"uart leaked into {doc_path.name}"
        for lit in (f"ssh {host}", f'"{host}"', f"`{host}`"):
            assert lit not in doc_text, f"host {lit!r} leaked into {doc_path.name}"

    assert serial not in seen_serials
    seen_serials.add(serial)
    assert (host, uart) not in seen_host_uarts
    seen_host_uarts.add((host, uart))

    if family == "esp32c6":
        recovery = board["recovery_uart_device"]
        assert UART_DEV_RE.match(recovery)
        assert (host, recovery) not in seen_host_uarts
        seen_host_uarts.add((host, recovery))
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
    assert tracked.stdout.strip() == "", f"boards/*.toml must not be tracked: {tracked.stdout}"


def test_openocd_configs_and_quirks_are_valid() -> None:
    cfg_procs: dict[str, set[str]] = {}
    for cfg_path in OPENOCD_PATHS:
        cfg = cfg_path.read_text(encoding="utf-8")
        for ch in ("$", "'", '"', "`"):
            assert ch not in cfg, f"unsafe shell character {ch!r} in {cfg_path.name}"
        assert cfg.count("{") == cfg.count("}") > 0
        assert cfg.count("[") == cfg.count("]") > 0
        rel = cfg_path.relative_to(REPO).as_posix()
        cfg_procs[rel] = set(TCL_PROC_DEF_RE.findall(cfg))

    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    for token in ("examine-start", "0x4400000001", "examine-end", "gdb-attach"):
        assert token in esp_cfg

    quirks = _load_all_quirks()
    for family, (spec, recipes) in quirks.items():
        _validate_family_spec(family, spec)
        _validate_family_recipes(family, spec["family"], recipes, cfg_procs)


def test_docs_have_no_leaks_or_forbidden_tokens() -> None:
    agents_text = (REPO / "AGENTS.md").read_text(encoding="utf-8")
    for required in (
        "DO NOT ASSUME, MEASURE FACTS",
        "Live silicon is the only source of truth.",
        "boards/<variant>-<probe_serial>.toml",
        "measured_at",
        "~/.ssh/config",
    ):
        assert required in agents_text

    for doc_path in DOC_PATHS:
        text = doc_path.read_text(encoding="utf-8")
        for forbidden in FORBIDDEN_DOC_TOKENS:
            assert forbidden not in text, f"{forbidden!r} found in {doc_path.name}"
        for pattern in LEAK_PATTERNS:
            match = pattern.search(text)
            assert not match, f"Hardware/host identifier {match.group(0)!r} leaked in {doc_path}"


def test_board_manifests_are_valid() -> None:
    quirks = _load_all_quirks()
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
                    "uart_device": "/dev/serial/by-id/usb-Probe_SYNTHETIC_SERIAL_01-if01",
                }
            },
        ),
        (
            "esp32c6_fh4-AA:BB:CC:DD:EE:FF",
            {
                "board": {
                    "measured_at": "2026-11-10T20:00:00Z",
                    "host": "lab-esp",
                    "family": "esp32c6",
                    "variant": "esp32c6_fh4",
                    "probe_serial": "AA:BB:CC:DD:EE:FF",
                    "uart_device": "/dev/serial/by-id/usb-JTAG_AA:BB:CC:DD:EE:FF-if00",
                    "recovery_uart_device": "/dev/serial/by-id/usb-CP2102N_0001-if00-port0",
                }
            },
        ),
    )
    synth_serials: set[str] = set()
    synth_uarts: set[tuple[str, str]] = set()
    for stem, sdoc in synthetic_docs:
        _validate_board_doc(stem, sdoc, quirks, doc_texts, synth_serials, synth_uarts)

    seen_serials: set[str] = set()
    seen_uarts: set[tuple[str, str]] = set()
    for path in BOARD_PATHS:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
        _validate_board_doc(path.stem, doc, quirks, doc_texts, seen_serials, seen_uarts)


def _assert_esp32c6_live_invariants(serial: str, vspec: dict, measure_out: str, host: str) -> None:
    octets = [part.lower() for part in serial.split(":")]
    efuse_mac_words = f"{''.join(octets[2:])} fffe{''.join(octets[:2])}"
    assert efuse_mac_words in measure_out, f"{serial} eFuse MAC mismatch:\n{measure_out}"
    assert any(rdid in measure_out for rdid in vspec["flash_rdids"]), (
        f"{serial} missing expected flash RDID in:\n{measure_out}"
    )
    esp_cfg = (REPO / "openocd" / "esp32c6-quirks.cfg").read_text(encoding="utf-8")
    a0_cmd = (
        f"flock -w 10 '/tmp/probe-{serial}.lock' openocd-esp32 "
        f"-c 'adapter serial {serial}' -f board/esp32c6-builtin.cfg -c '{esp_cfg}' "
        "-c 'init; halt; set a0_orig [lindex [reg a0] end]; reg a0 0xdeadbeef; "
        "esp32c6 arp_examine; halt; echo A0=[lindex [reg a0] end]; reg a0 [set a0_orig]; "
        "resume; shutdown'"
    )
    proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", host, a0_cmd],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0 and "A0=0xdeadbeef" in out, f"{serial} a0 clobbered:\n{out}"


@pytest.mark.skipif(os.environ.get("HW_LIVE") != "1", reason="set HW_LIVE=1 for live hardware E2E")
@pytest.mark.parametrize("path", LIVE_BOARD_PATHS, ids=_live_board_id)
def test_live_e2e_devices_and_recipes(path: Path) -> None:
    assert path.is_file(), "No untracked boards/*.toml cache files found for HW_LIVE=1"
    quirks = _load_all_quirks()
    board = tomllib.loads(path.read_text(encoding="utf-8"))["board"]
    host, family, variant, serial = (
        board["host"],
        board["family"],
        board["variant"],
        board["probe_serial"],
    )
    spec, recipes = quirks[family]
    vspec = spec["variants"][variant]

    devs = [board["uart_device"], *([board["recovery_uart_device"]] if family == "esp32c6" else [])]
    dev_check = " && ".join(f'test -c "{d}" -a -r "{d}" -a -w "{d}"' for d in devs)
    dev_proc = subprocess.run(
        ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", host, dev_check],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert dev_proc.returncode == 0, (
        f"{host} ({serial}) serial check failed:\n{dev_proc.stdout}{dev_proc.stderr}"
    )

    measure_cmd = _render_recipe(recipes["measure"], board)
    m_proc = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", measure_cmd],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    m_out = m_proc.stdout + m_proc.stderr
    assert m_proc.returncode == 0, f"{host} ({serial}) measure recipe failed:\n{m_out}"
    assert spec["family"]["openocd_version"] in m_out
    assert "Execution of event examine-" not in m_out
    for token in vspec["live_tokens"]:
        assert token in m_out, f"{serial} ({variant}) missing {token!r} in:\n{m_out}"

    if family == "esp32c6":
        _assert_esp32c6_live_invariants(serial, vspec, m_out, host)

    gdb_cmd = _render_recipe(recipes["gdb-probe"], board)
    g_proc = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", gdb_cmd],
        check=False,
        capture_output=True,
        text=True,
        timeout=20,
    )
    g_out = g_proc.stdout + g_proc.stderr
    assert g_proc.returncode == 0, f"{host} ({serial}) gdb-probe recipe failed:\n{g_out}"
    assert "pc" in g_out and "sp" in g_out
    if family == "esp32c6":
        assert "0x20000000" not in g_out.split("a0", 1)[1], f"{serial} gdb-probe clobbered a0"
