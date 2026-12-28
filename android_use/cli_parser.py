"""Argument parsing and dispatch for the source-distributed android-use CLI."""

from __future__ import annotations

import argparse
import os
import sys

from .android_device import resolve_device
from .command_handlers import (
    REMOVED_COMMANDS,
    command_adb,
    command_capture,
    command_current_app,
    command_deeplink,
    command_devices,
    command_doctor,
    command_dump,
    command_gesture,
    command_logcat,
    command_proxy,
    command_removed,
    command_screenshot,
    command_scroll_to,
    command_tap,
    command_wait,
)
from .gestures import (
    DEFAULT_DRAG_DURATION_S,
    DEFAULT_DRAG_HOLD_S,
    DEFAULT_DRAG_START_HOLD_S,
    DEFAULT_PAN_DURATION_S,
    DEFAULT_PAN_HOLD_S,
    DEFAULT_PINCH_ANGLE_DEG,
    DEFAULT_PINCH_DURATION_S,
    DEFAULT_PINCH_HOLD_S,
    DEFAULT_ROTATE_DURATION_S,
    DEFAULT_ROTATE_HOLD_S,
    DEFAULT_ROTATE_START_ANGLE_DEG,
)
from .logcat_commands import action_marker
from .proxy_device import MITMPROXY_CA_SDCARD_PATH
from .visual_capture import DEFAULT_JPEG_QUALITY, duration_arg


def add_serial(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-s",
        "--serial",
        help="ADB serial (USB, emulator, or network); default: $ANDROID_USE_SERIAL or the only online device",
    )


def add_format(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", choices=["text", "json"], default="text")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="android-use",
        description="Android evidence and semantic UI helper backed by ADB",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    devices = sub.add_parser("devices", help="list ADB devices and transport types")
    add_format(devices)
    devices.set_defaults(func=command_devices, resolve_device=False)

    doctor = sub.add_parser("doctor", help="check Python, ADB, the selected device, and optional tools")
    add_serial(doctor)
    add_format(doctor)
    doctor.add_argument("--check-ui", action="store_true", help="also run one UI hierarchy dump")
    doctor.add_argument("--timeout", type=float, default=10.0)
    doctor.set_defaults(func=command_doctor, resolve_device=False)

    adb = sub.add_parser("adb", help="run raw ADB with android-use device selection")
    add_serial(adb)
    adb.add_argument("--timeout", type=float, default=60.0)
    adb.add_argument("adb_args", nargs=argparse.REMAINDER, help="arguments after --")
    adb.set_defaults(func=command_adb)

    current = sub.add_parser("current-app", help="print the foreground package and Activity")
    add_serial(current)
    add_format(current)
    current.add_argument("--timeout", type=float, default=10.0)
    current.set_defaults(func=command_current_app)

    dump = sub.add_parser("dump", help="print a cleaned UI hierarchy")
    add_serial(dump)
    add_format(dump)
    dump.add_argument(
        "--compressed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="request compressed hierarchy output (default: true)",
    )
    dump.add_argument("--timeout", type=float, default=10.0)
    dump.add_argument("-o", "--out")
    dump.add_argument("--raw-out")
    dump.add_argument("--filter", "-q", help="case-insensitive substring filter on text, content-desc, or resource-id")
    dump.add_argument("--keep-id-regex", action="append", default=[], metavar="REGEX")
    dump.add_argument("--stats", action="store_true")
    dump.set_defaults(func=command_dump)

    tap = sub.add_parser(
        "tap",
        help="tap a tree target, input point, normalized point, or screenshot point",
    )
    add_serial(tap)
    add_format(tap)
    tap.add_argument("target_or_x", nargs="?")
    tap.add_argument("y", nargs="?", type=int)
    tap.add_argument("--text")
    tap.add_argument("--id", dest="target_id", help="tap by resource-id or short id")
    tap.add_argument("--desc", dest="target_desc", help="tap by content-desc")
    tap.add_argument("--normalized", nargs=2, type=float, metavar=("X", "Y"))
    tap.add_argument(
        "--from-screenshot",
        nargs=3,
        metavar=("IMAGE", "X", "Y"),
    )
    tap.add_argument("--contains", action="store_true")
    tap.add_argument("--match-index", type=int, default=0)
    tap.add_argument("--scroll-if-needed", action="store_true")
    tap.add_argument("--container")
    tap.add_argument("--container-index", type=int, default=0)
    tap.add_argument(
        "--scroll-direction",
        choices=["forth", "back", "up", "down", "left", "right"],
        default="forth",
    )
    tap.add_argument("--attempts", type=int, default=5)
    tap.add_argument("--scroll-duration", type=float, default=0.3)
    tap.add_argument("--mark", metavar="IMAGE")
    tap.add_argument(
        "--verify-change",
        action="store_true",
        help="fail if Activity and UI tree do not change after tap",
    )
    tap.add_argument(
        "--verify-delay",
        type=duration_arg,
        default=0.5,
        help="wait before post-tap dump/verify (e.g. 500ms, 1.0, 1s; default: 0.5s)",
    )
    tap.add_argument(
        "-D",
        "--dump",
        action="store_true",
        help="print cleaned UI hierarchy after tap (waits --verify-delay)",
    )
    tap.add_argument(
        "-q",
        "--filter",
        help="case-insensitive substring filter for post-tap --dump output (implies --dump)",
    )
    tap.add_argument("--no-evidence", action="store_true")
    tap.set_defaults(func=command_tap)

    gesture = sub.add_parser(
        "gesture",
        help="run single- and two-finger touch gestures (pinch, pan, rotate, drag)",
    )
    gesture_sub = gesture.add_subparsers(dest="gesture_action", required=True)

    def configure_gesture_common(
        subparser: argparse.ArgumentParser,
        *,
        default_duration: float,
        default_hold: float,
        default_start_hold: float = 0.0,
    ) -> None:
        add_serial(subparser)
        add_format(subparser)
        subparser.add_argument(
            "--normalized",
            action="store_true",
            help="interpret --center / --from / --to coordinates as normalized [0, 1]",
        )
        subparser.add_argument(
            "--from-screenshot",
            metavar="IMAGE",
            help="map --center / --from / --to from screenshot pixel coordinates",
        )
        subparser.add_argument(
            "--duration",
            type=duration_arg,
            default=default_duration,
            help=f"movement duration (default: {round(default_duration * 1000)}ms)",
        )
        subparser.add_argument(
            "--start-hold",
            type=duration_arg,
            default=default_start_hold,
            help=f"hold duration before movement (default: {round(default_start_hold * 1000)}ms)",
        )
        subparser.add_argument(
            "--hold",
            type=duration_arg,
            default=default_hold,
            help=f"settle hold before lift-off (default: {round(default_hold * 1000)}ms; 0ms allows fling)",
        )
        subparser.add_argument("--steps", type=int, help="number of interpolated move frames")
        subparser.add_argument(
            "--verify-change",
            action="store_true",
            help="fail if Activity and UI tree do not change after gesture",
        )
        subparser.add_argument(
            "--verify-delay",
            type=duration_arg,
            default=0.5,
            help="wait before post-gesture dump/verify (e.g. 500ms, 1s; default: 0.5s)",
        )
        subparser.add_argument(
            "-D",
            "--dump",
            action="store_true",
            help="print cleaned UI hierarchy after gesture (waits --verify-delay)",
        )
        subparser.add_argument(
            "-q",
            "--filter",
            help="case-insensitive substring filter for post-gesture --dump output (implies --dump)",
        )
        subparser.add_argument("--no-evidence", action="store_true")
        subparser.set_defaults(func=command_gesture)

    def add_gesture_selector(subparser: argparse.ArgumentParser) -> None:
        subparser.add_argument("--text", help="anchor center by node text/desc/id")
        subparser.add_argument("--id", dest="target_id", help="anchor center by resource-id or short id")
        subparser.add_argument("--desc", dest="target_desc", help="anchor center by content-desc")
        subparser.add_argument("--contains", action="store_true")
        subparser.add_argument("--match-index", type=int, default=0)

    pinch = gesture_sub.add_parser("pinch", help="two-finger pinch/zoom around a center point")
    configure_gesture_common(
        pinch,
        default_duration=DEFAULT_PINCH_DURATION_S,
        default_hold=DEFAULT_PINCH_HOLD_S,
    )
    add_gesture_selector(pinch)
    pinch.add_argument("--center", metavar="X,Y", help="pinch center (default: screen center)")
    pinch.add_argument("--scale", type=float, required=True, help="target spread multiplier (>0, !=1)")
    pinch.add_argument("--spread", type=float, help="starting finger spacing in logical px")
    pinch.add_argument(
        "--angle",
        type=float,
        default=DEFAULT_PINCH_ANGLE_DEG,
        help="finger axis angle in degrees (default: 45)",
    )

    pan = gesture_sub.add_parser("pan", help="two-finger parallel pan from --from to --to")
    configure_gesture_common(
        pan,
        default_duration=DEFAULT_PAN_DURATION_S,
        default_hold=DEFAULT_PAN_HOLD_S,
    )
    pan.add_argument("--from", dest="from_point", metavar="X1,Y1", required=True)
    pan.add_argument("--to", dest="to_point", metavar="X2,Y2", required=True)
    pan.add_argument("--spread", type=float, help="finger spacing in logical px orthogonal to motion")

    rotate = gesture_sub.add_parser("rotate", help="two-finger circular rotation around a center point")
    configure_gesture_common(
        rotate,
        default_duration=DEFAULT_ROTATE_DURATION_S,
        default_hold=DEFAULT_ROTATE_HOLD_S,
    )
    add_gesture_selector(rotate)
    rotate.add_argument("--center", metavar="X,Y", help="rotation center (default: screen center)")
    rotate.add_argument("--angle", type=float, required=True, help="signed rotation degrees (+CW, -CCW)")
    rotate.add_argument("--radius", type=float, help="finger circle radius in logical px")
    rotate.add_argument(
        "--start-angle",
        type=float,
        default=DEFAULT_ROTATE_START_ANGLE_DEG,
        help="starting finger axis angle in degrees (default: 0)",
    )

    drag = gesture_sub.add_parser("drag", help="precise single-finger drag with optional holds")
    configure_gesture_common(
        drag,
        default_duration=DEFAULT_DRAG_DURATION_S,
        default_hold=DEFAULT_DRAG_HOLD_S,
        default_start_hold=DEFAULT_DRAG_START_HOLD_S,
    )
    add_gesture_selector(drag)
    drag.add_argument("--from", dest="from_point", metavar="X1,Y1", help="start coordinate (or use --text/--id/--desc)")
    drag.add_argument("--to", dest="to_point", metavar="X2,Y2", required=True)

    wait_parser = sub.add_parser(
        "wait",
        help="wait for UI text, Activity, active log, or a stable screen",
    )
    add_serial(wait_parser)
    add_format(wait_parser)
    condition = wait_parser.add_mutually_exclusive_group(required=True)
    condition.add_argument("--text")
    condition.add_argument("--id", dest="target_id")
    condition.add_argument("--desc", dest="target_desc")
    condition.add_argument("--text-gone")
    condition.add_argument("--activity", metavar="REGEX")
    condition.add_argument("--log", metavar="REGEX")
    condition.add_argument("--screen-stable", type=duration_arg, metavar="DURATION")
    wait_parser.add_argument(
        "--state",
        choices=["enabled", "disabled", "selected", "checked", "unchecked"],
    )
    wait_parser.add_argument("--after-seen", action="store_true")
    wait_parser.add_argument("--contains", action="store_true")
    wait_parser.add_argument("--match-index", type=int, default=0)
    wait_parser.add_argument("--timeout", type=duration_arg, default=8.0)
    wait_parser.add_argument("--interval", type=duration_arg, default=0.5)
    wait_parser.add_argument(
        "--change-threshold",
        type=float,
        default=0.003,
        help="maximum changed sampled-pixel ratio for --screen-stable (default: 0.003)",
    )
    wait_parser.add_argument("--no-evidence", action="store_true")
    wait_parser.set_defaults(func=command_wait)

    scroll = sub.add_parser("scroll-to", help="find a target in a UI-tree scroll container")
    add_serial(scroll)
    add_format(scroll)
    scroll_target = scroll.add_mutually_exclusive_group(required=True)
    scroll_target.add_argument("--text")
    scroll_target.add_argument("--id", dest="target_id")
    scroll_target.add_argument("--desc", dest="target_desc")
    scroll.add_argument("--contains", action="store_true")
    scroll.add_argument("--match-index", type=int, default=0)
    scroll.add_argument("--container", help="selector, horizontal, or vertical")
    scroll.add_argument("--container-index", type=int, default=0)
    scroll.add_argument(
        "--direction",
        "--dir",
        choices=["forth", "back", "up", "down", "left", "right"],
        default="forth",
    )
    scroll.add_argument("--attempts", type=int, default=5)
    scroll.add_argument("--duration", type=float, default=0.3)
    scroll.add_argument(
        "--verify-delay",
        type=duration_arg,
        default=0.5,
        help="wait after each scroll swipe before re-dumping (default: 0.5s)",
    )
    scroll.add_argument(
        "-D",
        "--dump",
        action="store_true",
        help="print cleaned UI hierarchy after target is found",
    )
    scroll.add_argument(
        "-q",
        "--filter",
        help="case-insensitive substring filter for --dump output (implies --dump)",
    )
    scroll.add_argument(
        "--stop-on-no-progress",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    scroll.add_argument("--no-evidence", action="store_true")
    scroll.set_defaults(func=command_scroll_to)

    screenshot = sub.add_parser(
        "screenshot",
        help="save a full-resolution screenshot (JPEG Q85 by default; .png path or --png for PNG)",
    )
    add_serial(screenshot)
    add_format(screenshot)
    screenshot.add_argument("out", nargs="?")
    screenshot.add_argument("-o", "--out", dest="out_flag")
    screenshot.add_argument("--png", action="store_true", help="save lossless PNG instead of JPEG")
    screenshot.add_argument(
        "--quality",
        type=int,
        default=DEFAULT_JPEG_QUALITY,
        help="JPEG quality 1-100 (default: 85)",
    )
    screenshot.add_argument("--timeout", type=float, default=10.0)
    screenshot.set_defaults(func=command_screenshot)

    def configure_capture(capture: argparse.ArgumentParser, alias: bool) -> None:
        add_serial(capture)
        add_format(capture)
        capture.add_argument("--fps", type=float, default=7.0)
        capture.add_argument("--duration", type=duration_arg, default=3.0)
        capture.add_argument("--out", metavar="DIR")
        capture.add_argument("--trigger", metavar="text:VALUE|text-gone:VALUE")
        capture.add_argument("--before", type=duration_arg, default=0.5)
        capture.add_argument("--after", type=duration_arg, default=3.0)
        capture.add_argument("--timeout", type=duration_arg, default=30.0)
        capture.add_argument("--trigger-interval", type=duration_arg, default=0.5)
        capture.add_argument("--contains", action="store_true")
        capture.add_argument("--allow-already-gone", action="store_true")
        capture.add_argument("--no-logcat", action="store_true")
        capture.set_defaults(func=command_capture, deprecated_alias=alias)

    configure_capture(
        sub.add_parser("capture", help="capture a 7 FPS short screenshot sequence"),
        False,
    )

    deeplink = sub.add_parser("deeplink", help="open a URI and optionally verify its result")
    add_serial(deeplink)
    add_format(deeplink)
    deeplink.add_argument("uri")
    deeplink.add_argument("--wait", action="store_true")
    deeplink.add_argument("--timeout", type=float, default=60.0)
    deeplink.add_argument("--expect-activity", metavar="REGEX")
    deeplink.add_argument("--expect-log", metavar="REGEX")
    deeplink.add_argument("--expect-text")
    deeplink.add_argument("--assert-timeout", type=duration_arg, default=10.0)
    deeplink.add_argument("--no-evidence", action="store_true")
    deeplink.set_defaults(func=command_deeplink)

    logcat = sub.add_parser("logcat", help="manage one persistent host-supervised logcat stream")
    logcat_sub = logcat.add_subparsers(dest="logcat_action", required=True)
    log_start = logcat_sub.add_parser("start")
    add_serial(log_start)
    add_format(log_start)
    log_start.add_argument("--package", help="label the file; still captures all device logs")
    log_start.add_argument("--clear", action="store_true")
    log_start.add_argument("--timeout", type=float, default=3.0)
    log_start.set_defaults(func=command_logcat)
    log_status = logcat_sub.add_parser("status")
    add_serial(log_status)
    add_format(log_status)
    log_status.set_defaults(func=command_logcat)
    log_stop = logcat_sub.add_parser("stop")
    add_serial(log_stop)
    add_format(log_stop)
    log_stop.add_argument("--timeout", type=float, default=5.0)
    log_stop.set_defaults(func=command_logcat)

    proxy = sub.add_parser("proxy", help="optional mitmdump-backed capture and mock")
    proxy_sub = proxy.add_subparsers(dest="proxy_action", required=True)
    proxy_start = proxy_sub.add_parser("start")
    add_serial(proxy_start)
    proxy_start.add_argument("--port", type=int, default=8080)
    proxy_start.add_argument("--host", default="127.0.0.1")
    proxy_start.add_argument("--mock")
    proxy_start.add_argument("--no-capture", action="store_true")
    proxy_start.add_argument("--timeout", type=float, default=10.0)
    proxy_start.add_argument("--no-device-proxy", action="store_true")
    proxy_start.add_argument("--no-reverse", action="store_true")
    proxy_start.add_argument("--skip-cert-check", action="store_true")
    proxy_stop = proxy_sub.add_parser("stop")
    add_serial(proxy_stop)
    proxy_stop.add_argument("--port", type=int, default=8080)
    proxy_stop.add_argument("--timeout", type=float, default=5.0)
    proxy_stop.add_argument("--no-restore-proxy", action="store_true")
    proxy_status = proxy_sub.add_parser("status")
    add_serial(proxy_status)
    proxy_status.add_argument("--timeout", type=float, default=1.0)
    proxy_doctor = proxy_sub.add_parser("doctor")
    add_serial(proxy_doctor)
    proxy_doctor.add_argument("--timeout", type=float, default=1.0)
    proxy_dump = proxy_sub.add_parser("dump")
    add_serial(proxy_dump)
    proxy_dump.add_argument("--format", choices=["text", "json", "har"], default="text")
    proxy_dump.add_argument("-o", "--out")
    proxy_dump.add_argument("--timeout", type=float, default=10.0)
    proxy_mock = proxy_sub.add_parser("mock")
    add_serial(proxy_mock)
    proxy_mock.add_argument("rules")
    proxy_mock.add_argument("--timeout", type=float, default=5.0)
    proxy_cert = proxy_sub.add_parser("cert")
    cert_sub = proxy_cert.add_subparsers(dest="cert_action", required=True)
    cert_status = cert_sub.add_parser("status")
    add_serial(cert_status)
    cert_instructions = cert_sub.add_parser("instructions")
    add_serial(cert_instructions)
    cert_push = cert_sub.add_parser("push")
    add_serial(cert_push)
    cert_push.add_argument("--cert")
    cert_push.add_argument("--device-path", default=MITMPROXY_CA_SDCARD_PATH)
    cert_root = cert_sub.add_parser("install-root")
    add_serial(cert_root)
    cert_root.add_argument("--cert")
    cert_root.add_argument("--device-path", default=MITMPROXY_CA_SDCARD_PATH)
    cert_root.add_argument("--reboot", action="store_true")
    proxy.set_defaults(func=command_proxy)

    return parser


def main(argv: list[str] | None = None) -> int:
    os.umask(0o077)
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] in REMOVED_COMMANDS:
        return command_removed(
            argparse.Namespace(command=raw_argv[0], removed_args=raw_argv[1:])
        )
    if raw_argv and raw_argv[0] == "capture-burst":
        print("warning: capture-burst was renamed to capture", file=sys.stderr)
        raw_argv[0] = "capture"
    args = build_parser().parse_args(raw_argv)
    if getattr(args, "resolve_device", True):
        try:
            device = resolve_device(getattr(args, "serial", None))
            args.resolved_serial = device.serial
            args.resolved_transport = device.transport
        except SystemExit as exc:
            print(str(exc), file=sys.stderr)
            return 1
    serial = getattr(args, "resolved_serial", None)
    if args.command == "logcat":
        return args.func(args)
    with action_marker(serial, args.command):
        return args.func(args)
