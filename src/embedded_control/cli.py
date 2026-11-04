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
from embedded_control.evaluator import debug_target, discover_probes, extract_capability_profile
from embedded_control.loader import check_target, load_checked
from embedded_control.model import ProbeError, ProtocolError, ProvenanceError, VerifyError
from embedded_control.probe import CommandRunner, run_ssh_command

ERROR_TAGS = (
    (ProvenanceError, "ERR_PROVENANCE"),
    (VerifyError, "ERR_VERIFY"),
    (ProtocolError, "ERR_PROTOCOL"),
    (ProbeError, "ERR_PROBE"),
)


def _add_dlt(subcommand: argparse.ArgumentParser, is_rpc: bool) -> None:
    subcommand.add_argument("--transport", choices=("sram", "uart"), default="sram")
    subcommand.add_argument("--host", required=True)
    subcommand.add_argument("--board", type=Path)
    subcommand.add_argument("--image", type=Path)
    subcommand.add_argument("--device", default="/dev/ttyACM0")
    subcommand.add_argument("--baud", type=int, default=115200)
    subcommand.add_argument("--timeout-ms", type=int, default=1000)
    if not is_rpc:
        subcommand.add_argument("--symbol", default="trace_ringbuffer")
        subcommand.add_argument("--limit", type=int, default=1)
        return
    subcommand.add_argument("--service", required=True)
    subcommand.add_argument("--args", nargs="*", type=int, default=())
    subcommand.add_argument("--wait-ms", type=int, default=50)
    subcommand.add_argument("--trace-symbol", default="trace_ringbuffer")
    subcommand.add_argument("--rpc-symbol", default="rpc_ringbuffer")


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
    dbg.add_argument("--read-address", required=True, type=lambda s: int(s, 0))
    dbg.add_argument("--word-count", type=int, default=1)
    for name in ("check", "load"):
        subcommand = sub.add_parser(name)
        subcommand.add_argument("--board", required=True, type=Path)
        subcommand.add_argument("--profile", type=Path)
        subcommand.add_argument("--image", required=(name == "load"), type=Path)
        subcommand.add_argument("--memory", required=(name == "load"), choices=("flash", "sram"))
        if name == "load":
            subcommand.add_argument("--host", required=True)
    _add_dlt(sub.add_parser("trace"), is_rpc=False)
    _add_dlt(sub.add_parser("rpc"), is_rpc=True)
    return parser


def _require_sram(args: argparse.Namespace) -> tuple[Path, Path]:
    if args.board is None or args.image is None:
        raise ValueError("--board and --image are required when --transport is 'sram'")
    return args.board, args.image


def _run_dlt(args: argparse.Namespace, context: str, runner: CommandRunner) -> int:
    if args.command == "trace":
        if args.transport == "uart":
            report = trace_uart(
                args.host,
                args.device,
                baud=args.baud,
                limit=args.limit,
                timeout_ms=args.timeout_ms,
                runner=runner,
            )
        else:
            board, image = _require_sram(args)
            report = trace_sram(board, image, args.host, symbol=args.symbol, runner=runner)
        sys.stdout.write(format_trace_report(report))
        return 0
    service_id = parse_service_id(args.service)
    if args.transport == "uart":
        rpc_report = rpc_uart(
            args.host,
            args.device,
            service_id,
            args.args,
            baud=args.baud,
            timeout_ms=args.timeout_ms,
            runner=runner,
        )
    else:
        board, image = _require_sram(args)
        rpc_report = rpc_sram(
            board,
            image,
            args.host,
            service_id,
            args.args,
            wait_ms=args.wait_ms,
            trace_symbol=args.trace_symbol,
            rpc_symbol=args.rpc_symbol,
            runner=runner,
        )
    if rpc_report.status != 0:
        msg = (
            f"service 0x{rpc_report.service_id:08x} returned status "
            f"{rpc_report.status} (detail {rpc_report.detail})"
        )
        print(f"{context} [ERR_RPC]: {msg}")
        return 1
    sys.stdout.write(format_rpc_report(rpc_report))
    return 0


def _run_evaluator(args: argparse.Namespace, runner: CommandRunner) -> int:
    if args.command == "discover":
        sys.stdout.write(format_discovery_report(discover_probes(args.host, runner)))
    elif args.command == "extract":
        text = format_capability_profile(extract_capability_profile(args.board, args.host, runner))
        if args.output is not None:
            args.output.write_text(text, encoding="utf-8")
        sys.stdout.write(text)
    else:
        snap = debug_target(args.board, args.host, args.read_address, args.word_count, runner)
        sys.stdout.write(format_debug_snapshot(snap))
    return 0


def _dispatch(args: argparse.Namespace, context: str, runner: CommandRunner) -> int:
    if args.command in ("discover", "extract", "debug"):
        return _run_evaluator(args, runner)
    if args.command in ("check", "load"):
        kw = {"profile_path": args.profile, "image_path": args.image, "memory": args.memory}
        checked = check_target(args.board, **kw)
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
    except (ProvenanceError, VerifyError, ProtocolError, ProbeError) as error:
        tag = next(label for cls, label in ERROR_TAGS if isinstance(error, cls))
        print(f"{context} [{tag}]: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"{context} [ERR_CONFIG]: {error}", file=sys.stderr)
        return 2
