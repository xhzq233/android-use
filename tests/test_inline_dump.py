from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "android-use"
sys.path.insert(0, str(ROOT))

from android_use.android_device import DisplayMetrics
from android_use.cli_parser import build_parser, main as cli_main
from android_use.ui_semantics import UISnapshot


PKG = "com.example.app"


def _snap(xml: str, activity: str = "MainActivity") -> UISnapshot:
    return UISnapshot(
        xml=xml,
        root=ET.fromstring(xml),
        package=PKG,
        activity=activity,
        elapsed_ms=80.0,
    )


XML_BEFORE = f"""
<hierarchy>
  <node package="{PKG}" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node package="{PKG}" class="android.widget.TextView" text="导入照片"
          resource-id="{PKG}:id/btn_import" clickable="true" bounds="[100,200][300,300]" />
  </node>
</hierarchy>
"""

XML_AFTER = f"""
<hierarchy>
  <node package="{PKG}" class="android.widget.FrameLayout" bounds="[0,0][1080,2400]">
    <node package="{PKG}" class="android.widget.TextView" text="本地相册"
          resource-id="{PKG}:id/tv_album" clickable="true" bounds="[50,100][250,180]" />
    <node package="{PKG}" class="android.widget.TextView" text="取消"
          resource-id="{PKG}:id/btn_cancel" clickable="true" bounds="[800,100][1000,180]" />
  </node>
</hierarchy>
"""


class InlineDumpTest(unittest.TestCase):
    def test_verify_delay_accepts_duration_and_float_on_tap_and_scroll(self) -> None:
        parser = build_parser()
        t_ms = parser.parse_args(["tap", "100", "200", "-D", "--verify-delay", "500ms"])
        self.assertTrue(t_ms.dump)
        self.assertAlmostEqual(t_ms.verify_delay, 0.5)

        t_float = parser.parse_args(["tap", "100", "200", "--dump", "--verify-delay", "1.25"])
        self.assertAlmostEqual(t_float.verify_delay, 1.25)

        t_sec = parser.parse_args(["tap", "100", "200", "-q", "相册", "--verify-delay", "2s"])
        self.assertEqual(t_sec.filter, "相册")
        self.assertAlmostEqual(t_sec.verify_delay, 2.0)

        s_args = parser.parse_args(["scroll-to", "--text", "目标", "-D", "--verify-delay", "300ms", "-q", "目标"])
        self.assertTrue(s_args.dump)
        self.assertEqual(s_args.filter, "目标")
        self.assertAlmostEqual(s_args.verify_delay, 0.3)

    def test_help_documents_dump_flags_on_tap_gesture_and_scroll(self) -> None:
        for subcmd in (["tap", "--help"], ["gesture", "drag", "--help"], ["scroll-to", "--help"]):
            res = subprocess.run(
                [sys.executable, "-S", str(CLI), *subcmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            self.assertIn("-D, --dump", res.stdout)
            self.assertIn("cleaned UI hierarchy", res.stdout)
            self.assertIn("-q FILTER, --filter FILTER", res.stdout)
            if subcmd[0] != "scroll-to":
                self.assertIn("fail if Activity and UI tree", res.stdout)

    def test_tap_dump_json_includes_tree_and_filter_implies_dump(self) -> None:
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
                side_effect=[_snap(XML_BEFORE), _snap(XML_AFTER, "AlbumActivity")],
            ),
            mock.patch(
                "android_use.command_handlers.run_adb_shell",
                return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
            ),
            mock.patch("sys.stdout", stdout),
            mock.patch("sys.stderr", stderr),
        ):
            status = cli_main(
                [
                    "tap",
                    "--text",
                    "导入照片",
                    "-D",
                    "--verify-delay",
                    "0ms",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(status, 0, stderr.getvalue())
        payload = json.loads(stdout.getvalue())
        self.assertIn("tree", payload)
        self.assertIn("本地相册", payload["tree"])
        self.assertIn("取消", payload["tree"])

        # --filter alone implies --dump and narrows the returned tree
        stdout_f = io.StringIO()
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
                return_value=_snap(XML_AFTER, "AlbumActivity"),
            ),
            mock.patch(
                "android_use.command_handlers.run_adb_shell",
                return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
            ),
            mock.patch("sys.stdout", stdout_f),
        ):
            status_f = cli_main(["tap", "200", "250", "-q", "相册", "--verify-delay", "0"])
        self.assertEqual(status_f, 0)
        text_out = stdout_f.getvalue()
        self.assertIn("tapped input=(200,250)", text_out)
        self.assertIn("本地相册", text_out)
        self.assertNotIn("取消", text_out)

    def test_gesture_short_dump_and_filter(self) -> None:
        stdout = io.StringIO()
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
                return_value=_snap(XML_AFTER),
            ),
            mock.patch(
                "android_use.command_handlers.execute_gesture",
                return_value=["OK", "1", "210"],
            ),
            mock.patch("sys.stdout", stdout),
        ):
            status = cli_main(
                [
                    "gesture",
                    "drag",
                    "--from",
                    "540,1600",
                    "--to",
                    "540,800",
                    "-D",
                    "--filter",
                    "相册",
                    "--verify-delay",
                    "0ms",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(status, 0)
        payload = json.loads(stdout.getvalue())
        self.assertIn("本地相册", payload["tree"])
        self.assertNotIn("取消", payload["tree"])

    def test_scroll_to_inline_dump_reuses_snapshot(self) -> None:
        stdout = io.StringIO()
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
                "android_use.command_handlers.snapshot",
                return_value=_snap(XML_AFTER),
            ) as mock_snap,
            mock.patch("sys.stdout", stdout),
        ):
            status = cli_main(
                [
                    "scroll-to",
                    "--text",
                    "本地相册",
                    "-D",
                    "--filter",
                    "相册",
                    "--format",
                    "json",
                ]
            )
        self.assertEqual(status, 0)
        mock_snap.assert_called_once()
        payload = json.loads(stdout.getvalue())
        self.assertIn("本地相册", payload["tree"])
        self.assertNotIn("取消", payload["tree"])


if __name__ == "__main__":
    unittest.main()
