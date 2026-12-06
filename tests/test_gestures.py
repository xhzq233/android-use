from __future__ import annotations

import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from android_use.android_device import DisplayMetrics
from android_use.cli_parser import main as cli_main
from android_use.gestures import (
    AUTH_PREFIX_BYTES,
    MAX_REQUEST_BYTES,
    format_drag_command,
    format_gesture2_command,
    parse_point,
    plan_drag,
    plan_pan,
    plan_pinch,
    plan_rotate,
    resolve_point,
)
from android_use.persistent_ui import ServerCommandError
from android_use.ui_semantics import UISnapshot
from android_use.visual_capture import RawScreenshot, write_png


def make_snapshot(xml: str, *, activity: str = "com.example/.MainActivity") -> UISnapshot:
    return UISnapshot(
        xml=xml,
        root=ET.fromstring(xml),
        package="com.example",
        activity=activity,
        elapsed_ms=10.0,
    )


class GesturesUnitTest(unittest.TestCase):
    def test_display_metrics_logical_dimensions_follow_rotation(self) -> None:
        portrait = DisplayMetrics(1080, 2400, 1080, 2400, 0)
        self.assertEqual(portrait.logical_size, (1080, 2400))

        inverted = DisplayMetrics(1080, 2400, 1080, 2400, 2)
        self.assertEqual(inverted.logical_size, (1080, 2400))

        unknown = DisplayMetrics(1080, 2400, 1080, 2400, None)
        self.assertEqual(unknown.logical_size, (1080, 2400))

        landscape_cw = DisplayMetrics(1080, 2400, 1080, 2400, 1)
        self.assertEqual((landscape_cw.logical_width, landscape_cw.logical_height), (2400, 1080))

        landscape_ccw = DisplayMetrics(1080, 2400, 900, 2000, 3)
        self.assertEqual(landscape_ccw.logical_size, (2000, 900))

    def test_parse_and_resolve_points_in_portrait_and_landscape(self) -> None:
        self.assertEqual(parse_point("540,1200"), (540.0, 1200.0))
        self.assertEqual(parse_point(" 0.5 , 0.25 "), (0.5, 0.25))
        with self.assertRaises(ValueError):
            parse_point("540")
        with self.assertRaises(ValueError):
            parse_point("nan,100")

        landscape = DisplayMetrics(1080, 2400, 1080, 2400, 1).logical_size
        self.assertEqual(
            resolve_point((0.5, 0.5), landscape, normalized=True),
            (1200.0, 540.0),
        )
        self.assertEqual(
            resolve_point((600.0, 270.0), landscape, screenshot_size=(1200, 540)),
            (1200.0, 540.0),
        )
        with self.assertRaisesRegex(ValueError, "cannot be used together"):
            resolve_point((0.5, 0.5), landscape, normalized=True, screenshot_size=(2400, 1080))
        with self.assertRaisesRegex(ValueError, "outside logical display"):
            resolve_point((2400.0, 500.0), landscape)

    def test_plan_pinch_defaults_scale_and_min_span_guard(self) -> None:
        zoom_in = plan_pinch((1080, 2400), scale=2.0)
        self.assertEqual(zoom_in.kind, "pinch")
        self.assertEqual(zoom_in.pointers, 2)
        self.assertEqual(zoom_in.duration_ms, 400)
        self.assertEqual(zoom_in.end_hold_ms, 50)
        self.assertEqual(zoom_in.steps, 25)
        self.assertEqual(zoom_in.details["center"], [540.0, 1200.0])
        self.assertAlmostEqual(zoom_in.details["startSpread"], 216.0)
        self.assertAlmostEqual(zoom_in.details["endSpread"], 432.0)
        self.assertTrue(zoom_in.wire_command.startswith("GESTURE2 540.00 1200.00 108.00 45.00 540.00 1200.00 216.00 45.00 400 25 0 50"))
        self.assertLess(len(zoom_in.wire_command.encode("ascii")), MAX_REQUEST_BYTES - AUTH_PREFIX_BYTES)

        zoom_out = plan_pinch((1080, 2400), scale=0.25)
        self.assertAlmostEqual(zoom_out.details["startSpread"], 540.0)
        self.assertAlmostEqual(zoom_out.details["endSpread"], 135.0)

        for invalid_scale in (0.0, -1.5, 1.0, math.nan, math.inf):
            with self.assertRaises(ValueError):
                plan_pinch((1080, 2400), scale=invalid_scale)

        with self.assertRaisesRegex(ValueError, ">= 60px"):
            plan_pinch((1080, 2400), scale=0.2, spread=200.0)

        with self.assertRaisesRegex(ValueError, "outside logical display"):
            plan_pinch((1080, 2400), center=(100.0, 1200.0), scale=2.0, spread=200.0, angle=0.0)

    def test_plan_pan_uses_orthogonal_spread_and_checks_bounds(self) -> None:
        horizontal = plan_pan((1080, 2400), start=(300.0, 1200.0), end=(780.0, 1200.0))
        self.assertEqual(horizontal.kind, "pan")
        self.assertEqual(horizontal.duration_ms, 350)
        self.assertEqual(horizontal.end_hold_ms, 50)
        self.assertAlmostEqual(horizontal.details["spread"], 162.0)
        # Moving along +X (0 deg) places fingers orthogonally at 90 deg (vertical pair).
        self.assertAlmostEqual(horizontal.details["fingerAxisAngle"], 90.0)
        p0, p1 = horizontal.details["pointerStarts"]
        self.assertAlmostEqual(p0[0], 300.0)
        self.assertAlmostEqual(p1[0], 300.0)
        self.assertAlmostEqual(abs(p0[1] - p1[1]), 162.0)

        # Clamps spread to [120, 240]
        small_screen = plan_pan((600, 1000), start=(200.0, 500.0), end=(400.0, 500.0))
        self.assertAlmostEqual(small_screen.details["spread"], 120.0)
        tablet = plan_pan((2000, 3000), start=(500.0, 1500.0), end=(1500.0, 1500.0))
        self.assertAlmostEqual(tablet.details["spread"], 240.0)

        with self.assertRaisesRegex(ValueError, "distinct"):
            plan_pan((1080, 2400), start=(500.0, 500.0), end=(500.0, 500.0))
        with self.assertRaisesRegex(ValueError, ">= 60px"):
            plan_pan((1080, 2400), start=(300.0, 500.0), end=(700.0, 500.0), spread=40.0)
        with self.assertRaisesRegex(ValueError, "outside logical display"):
            plan_pan((1080, 2400), start=(300.0, 30.0), end=(700.0, 30.0), spread=150.0)

    def test_plan_rotate_validates_full_swept_circular_arc(self) -> None:
        cw = plan_rotate((1080, 2400), angle=45.0)
        self.assertEqual(cw.kind, "rotate")
        self.assertAlmostEqual(cw.details["radius"], 194.4)
        self.assertEqual(cw.steps, 25)
        self.assertTrue(cw.wire_command.startswith("GESTURE2 540.00 1200.00 194.40 0.00 540.00 1200.00 194.40 45.00 "))

        large_turn = plan_rotate((1080, 2400), angle=-270.0, duration_s=0.2)
        self.assertEqual(large_turn.steps, 45)  # ceil(270 / 6) = 45 > round(200 / 16)

        # Endpoints at 45 deg and -45 deg are both inside x < 1000 (870 + 150*cos(45) = 976.1),
        # but the swept arc crosses 0 deg where x = 870 + 150 = 1020 >= 1000.
        with self.assertRaisesRegex(ValueError, "outside logical display"):
            plan_rotate(
                (1000, 2000),
                center=(870.0, 1000.0),
                angle=-90.0,
                radius=150.0,
                start_angle=45.0,
            )

        # Sweeping away from the right edge (45 -> 135) keeps both fingers inside [0, 1000).
        safe = plan_rotate(
            (1000, 2000),
            center=(870.0, 1000.0),
            angle=90.0,
            radius=150.0,
            start_angle=45.0,
        )
        self.assertEqual(safe.details["endAngle"], 135.0)

        with self.assertRaisesRegex(ValueError, "non-zero"):
            plan_rotate((1080, 2400), angle=0.0)
        with self.assertRaisesRegex(ValueError, ">= 60px"):
            plan_rotate((1080, 2400), angle=45.0, radius=20.0)

    def test_plan_drag_supports_holds_and_bounds_checking(self) -> None:
        plan = plan_drag(
            (1080, 2400),
            start=(120.0, 1800.0),
            end=(540.0, 1200.0),
            start_hold_s=0.5,
            duration_s=0.35,
            hold_s=0.1,
        )
        self.assertEqual(plan.kind, "drag")
        self.assertEqual(plan.pointers, 1)
        self.assertEqual(plan.start_hold_ms, 500)
        self.assertEqual(plan.duration_ms, 350)
        self.assertEqual(plan.end_hold_ms, 100)
        self.assertAlmostEqual(plan.total_duration_s, 0.95)
        self.assertEqual(plan.wire_command, "DRAG 120.00 1800.00 540.00 1200.00 350 22 500 100")

        with self.assertRaisesRegex(ValueError, "--duration"):
            plan_drag((1080, 2400), start=(100.0, 100.0), end=(200.0, 200.0), duration_s=16.0)
        with self.assertRaisesRegex(ValueError, "--start-hold"):
            plan_drag((1080, 2400), start=(100.0, 100.0), end=(200.0, 200.0), start_hold_s=6.0)
        with self.assertRaisesRegex(ValueError, "--steps"):
            plan_drag((1080, 2400), start=(100.0, 100.0), end=(200.0, 200.0), steps=1001)

    def test_wire_formatters_enforce_protocol_length_limit(self) -> None:
        self.assertLess(
            len(format_drag_command(1, 2, 3, 4, duration_ms=100, steps=10, start_hold_ms=0, end_hold_ms=50).encode("ascii")),
            MAX_REQUEST_BYTES - AUTH_PREFIX_BYTES,
        )
        self.assertLess(
            len(format_gesture2_command(1, 2, 30, 45, 1, 2, 60, 45, duration_ms=100, steps=10, start_hold_ms=0, end_hold_ms=50).encode("ascii")),
            MAX_REQUEST_BYTES - AUTH_PREFIX_BYTES,
        )

    def test_cli_gesture_dispatch_with_selector_screenshot_and_json_output(self) -> None:
        xml_before = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            "<hierarchy rotation='0'>"
            "<node package='com.example' class='android.widget.FrameLayout' bounds='[0,0][1080,2400]'>"
            "<node package='com.example' class='android.widget.TextView' text='Canvas' "
            "resource-id='com.example:id/canvas' bounds='[100,200][900,1800]' clickable='true'/>"
            "</node>"
            "</hierarchy>"
        )
        xml_after = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            "<hierarchy rotation='0'>"
            "<node package='com.example' class='android.widget.FrameLayout' bounds='[0,0][1080,2400]'>"
            "<node package='com.example' class='android.widget.TextView' text='Canvas Zoomed' "
            "resource-id='com.example:id/canvas' bounds='[100,200][900,1800]' clickable='true'/>"
            "</node>"
            "</hierarchy>"
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch(
                "android_use.cli_parser.resolve_device",
                return_value=SimpleNamespace(serial="USB123", transport="usb"),
            ),
            mock.patch(
                "android_use.cli_parser.action_marker",
                return_value=contextlib.nullcontext(),
            ),
            mock.patch(
                "android_use.command_handlers.display_metrics",
                return_value=DisplayMetrics(1080, 2400, 1080, 2400, 0),
            ),
            mock.patch(
                "android_use.command_handlers.snapshot",
                side_effect=[make_snapshot(xml_before), make_snapshot(xml_after)],
            ),
            mock.patch(
                "android_use.command_handlers.execute_gesture",
                return_value=["OK", "3", "418"],
            ) as execute,
            mock.patch("sys.stdout", stdout),
            mock.patch("sys.stderr", stderr),
        ):
            status = cli_main(
                [
                    "gesture",
                    "pinch",
                    "--id",
                    "canvas",
                    "--scale",
                    "1.8",
                    "--verify-change",
                    "--verify-delay",
                    "0ms",
                    "--dump",
                    "--no-evidence",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(status, 0, stderr.getvalue())
        payload = json.loads(stdout.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["gesture"], "pinch")
        self.assertEqual(payload["center"], [500.0, 1000.0])
        self.assertEqual(payload["serverElapsedMs"], 418)
        self.assertTrue(payload["changed"])
        self.assertIn("Canvas Zoomed", payload["tree"])
        execute.assert_called_once()
        self.assertEqual(execute.call_args.args[0], "USB123")
        self.assertAlmostEqual(execute.call_args.kwargs["duration_s"], 0.45)

    def test_cli_gesture_from_screenshot_and_server_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            shot_path = Path(temporary) / "screen.png"
            write_png(
                RawScreenshot(
                    width=540,
                    height=1200,
                    rgba=b"\x00\x00\x00\xff" * (540 * 1200),
                    pixel_format=1,
                    color_space=1,
                ),
                shot_path,
            )
            stderr = io.StringIO()
            with (
                mock.patch(
                    "android_use.cli_parser.resolve_device",
                    return_value=SimpleNamespace(serial="USB123", transport="usb"),
                ),
                mock.patch(
                    "android_use.cli_parser.action_marker",
                    return_value=contextlib.nullcontext(),
                ),
                mock.patch(
                    "android_use.command_handlers.display_metrics",
                    return_value=DisplayMetrics(1080, 2400, 1080, 2400, 0),
                ),
                mock.patch(
                    "android_use.command_handlers.execute_gesture",
                    side_effect=ServerCommandError("injectInputEvent returned false"),
                ) as execute,
                mock.patch("sys.stderr", stderr),
            ):
                status = cli_main(
                    [
                        "gesture",
                        "drag",
                        "--from-screenshot",
                        str(shot_path),
                        "--from",
                        "100,600",
                        "--to",
                        "400,600",
                        "--no-evidence",
                    ]
                )
            self.assertEqual(status, 1)
            self.assertIn("injectInputEvent returned false", stderr.getvalue())
            self.assertTrue(execute.call_args.args[1].startswith("DRAG 200.00 1200.00 800.00 1200.00 "))

    def test_cli_gesture_rejects_conflicting_anchor_flags(self) -> None:
        cases = [
            ["gesture", "pinch", "--center", "500,500", "--text", "Canvas", "--scale", "2.0"],
            ["gesture", "pinch", "--normalized", "--scale", "2.0"],
            ["gesture", "rotate", "--center", "0.5,0.5", "--normalized", "--from-screenshot", "/tmp/a.png", "--angle", "45"],
            ["gesture", "drag", "--to", "500,500"],
            ["gesture", "drag", "--from", "100,100", "--id", "btn", "--to", "500,500"],
            ["gesture", "pinch", "--text", "A", "--id", "B", "--scale", "2.0"],
        ]
        for argv in cases:
            stderr = io.StringIO()
            with (
                mock.patch(
                    "android_use.cli_parser.resolve_device",
                    return_value=SimpleNamespace(serial="USB123", transport="usb"),
                ),
                mock.patch(
                    "android_use.cli_parser.action_marker",
                    return_value=contextlib.nullcontext(),
                ),
                mock.patch("sys.stderr", stderr),
            ):
                status = cli_main(argv)
            self.assertEqual(status, 2, f"expected exit 2 for {argv}, stderr={stderr.getvalue()!r}")


if __name__ == "__main__":
    unittest.main()
