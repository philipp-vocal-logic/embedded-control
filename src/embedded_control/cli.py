"""Unified CLI entrypoint for embedded-control (hw) with fail-fast POSIX exit codes."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from embedded_control.config import (
    format_capability_profile,
    format_debug_snapshot,
    format_discovery_report,
    format_rpc_report,
    format_trace_report,
)
from embedded_control.dlt import parse_service_id, rpc_sram, rpc_uart, trace_sram, trace_uart
from embedded_control.evaluator import (
    check_tick_rate,
    debug_target,
    discover_probe_device,
    discover_probes,
    extract_capability_profile,
)
from embedded_control.loader import check_target, load_checked
from embedded_control.model import ControlError, parse_elf_symbol
from embedded_control.probe import CommandRunner, run_ssh_command


def _add_dlt_common(subcommand: argparse.ArgumentParser) -> None:
    subcommand.add_argument("--transport", choices=("sram", "uart"), default="sram")
    subcommand.add_argument("--host", required=True)
    subcommand.add_argument("--board", type=Path)
    subcommand.add_argument("--image", type=Path)
    subcommand.add_argument("--device")
    subcommand.add_argument("--baud", type=int, default=115200)
    subcommand.add_argument("--timeout-ms", type=int, default=1000)


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for the unified hw CLI."""
    parser = argparse.ArgumentParser(prog="hw", description="Unified embedded hardware CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("discover").add_argument("--host", required=True)
    ext = sub.add_parser("extract")
    ext.add_argument("--board", required=True, type=Path)
    ext.add_argument("--host", required=True)
    ext.add_argument("--output", type=Path)
    dbg = sub.add_parser("debug")
    dbg.add_argument("--board", required=True, type=Path)
    dbg.add_argument("--host", required=True)
    dbg.add_argument("--read-address", type=lambda s: int(s, 0))
    dbg.add_argument("--image", type=Path)
    dbg.add_argument("--symbol")
    dbg.add_argument("--word-count", type=int, default=1)
    smk = sub.add_parser("smoke")
    smk.add_argument("--board", required=True, type=Path)
    smk.add_argument("--image", required=True, type=Path)
    smk.add_argument("--host", required=True)
    smk.add_argument("--seconds", type=float, default=5.0)
    smk.add_argument("--tolerance", type=float, default=0.1)
    smk.add_argument("--symbol", default="tick_ms")
    chk = sub.add_parser("check")
    chk.add_argument("--board", required=True, type=Path)
    chk.add_argument("--profile", type=Path)
    chk.add_argument("--image", type=Path)
    chk.add_argument("--memory", choices=("flash", "sram"))
    ldr = sub.add_parser("load")
    ldr.add_argument("--board", required=True, type=Path)
    ldr.add_argument("--profile", type=Path)
    ldr.add_argument("--image", required=True, type=Path)
    ldr.add_argument("--memory", required=True, choices=("flash", "sram"))
    ldr.add_argument("--host", required=True)
    trc = sub.add_parser("trace")
    _add_dlt_common(trc)
    trc.add_argument("--symbol", default="trace_ringbuffer")
    trc.add_argument("--limit", type=int, default=1)
    rpc = sub.add_parser("rpc")
    _add_dlt_common(rpc)
    rpc.add_argument("--service", required=True)
    rpc.add_argument("--args", nargs="*", type=int, default=())
    rpc.add_argument("--wait-ms", type=int, default=50)
    rpc.add_argument("--trace-symbol", default="trace_ringbuffer")
    rpc.add_argument("--rpc-symbol", default="rpc_ringbuffer")
    return parser


def _require_sram(args: argparse.Namespace) -> tuple[Path, Path]:
    if args.board is None or args.image is None:
        raise ValueError("--board and --image are required when --transport is 'sram'")
    return args.board, args.image


def _resolve_uart_device(args: argparse.Namespace, runner: CommandRunner) -> str:
    if args.device:
        return str(args.device)
    return discover_probe_device(args.board, args.host, runner) if args.board else "/dev/ttyACM0"


def _run_dlt(args: argparse.Namespace, context: str, runner: CommandRunner) -> int:
    if args.command == "trace":
        if args.transport == "uart":
            kw = {"baud": args.baud, "limit": args.limit, "timeout_ms": args.timeout_ms}
            report = trace_uart(args.host, _resolve_uart_device(args, runner), **kw, runner=runner)
        else:
            board, image = _require_sram(args)
            report = trace_sram(board, image, args.host, symbol=args.symbol, runner=runner)
        sys.stdout.write(format_trace_report(report))
        return 0
    service_id = parse_service_id(args.service)
    if args.transport == "uart":
        kw_u = {"baud": args.baud, "timeout_ms": args.timeout_ms, "runner": runner}
        rep = rpc_uart(args.host, _resolve_uart_device(args, runner), service_id, args.args, **kw_u)
    else:
        board, image = _require_sram(args)
        kw_s = {"wait_ms": args.wait_ms, "trace_symbol": args.trace_symbol, "runner": runner}
        rep = rpc_sram(
            board, image, args.host, service_id, args.args, **kw_s, rpc_symbol=args.rpc_symbol
        )
    if rep.status != 0:
        msg = f"service 0x{rep.service_id:08x} returned status {rep.status} (detail {rep.detail})"
        print(f"{context} [ERR_RPC]: {msg}")
        return 1
    sys.stdout.write(format_rpc_report(rep))
    return 0


def _run_evaluator(args: argparse.Namespace, runner: CommandRunner) -> int:
    if args.command == "discover":
        sys.stdout.write(format_discovery_report(discover_probes(args.host, runner)))
    elif args.command == "extract":
        text = format_capability_profile(extract_capability_profile(args.board, args.host, runner))
        if args.output is not None:
            args.output.write_text(text, encoding="utf-8")
        sys.stdout.write(text)
    elif args.command == "smoke":
        addr = parse_elf_symbol(args.image.read_bytes(), args.symbol, expected_size=4)
        kw = {"seconds": args.seconds, "tolerance": args.tolerance, "runner": runner}
        _, violation = check_tick_rate(args.board, args.host, addr, **kw)
        if violation is not None:
            print(f"{args.image} [ERR_RATE]: {violation}")
            return 1
    else:
        pos = (args.board, args.host, args.read_address, args.word_count, runner)
        snap = debug_target(*pos, image_path=args.image, symbol=args.symbol)
        sys.stdout.write(format_debug_snapshot(snap))
    return 0


def _dispatch(args: argparse.Namespace, context: str, runner: CommandRunner) -> int:
    if args.command in ("discover", "extract", "debug", "smoke"):
        return _run_evaluator(args, runner)
    if args.command in ("check", "load"):
        checked = check_target(
            args.board, profile_path=args.profile, image_path=args.image, memory=args.memory
        )
        for violation in checked.violations:
            print(violation)
        if not checked.violations and args.command == "load":
            load_checked(checked, args.memory, args.host, runner)
        return 1 if checked.violations else 0
    return _run_dlt(args, context, runner)


def main(argv: Sequence[str] | None = None, runner: CommandRunner = run_ssh_command) -> int:
    """Run the unified hw CLI and return a POSIX exit code (0=ok, 1=violations, 2=error)."""
    args = build_parser().parse_args(argv)
    context = str(getattr(args, "board", None) or args.host)
    try:
        return _dispatch(args, context, runner)
    except ControlError as error:
        print(f"{context} [{error.error_tag}]: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"{context} [ERR_CONFIG]: {error}", file=sys.stderr)
        return 2
