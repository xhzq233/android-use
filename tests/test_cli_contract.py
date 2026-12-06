from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "android-use"
sys.path.insert(0, str(ROOT))


class CLIContractTest(unittest.TestCase):
    def test_help_exposes_only_retained_commands(self) -> None:
        completed = subprocess.run(
            [sys.executable, str(CLI), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        self.assertIn("capture", completed.stdout)
        self.assertIn("current-app", completed.stdout)
        self.assertNotIn("daemon", completed.stdout)
        self.assertNotIn("start-app", completed.stdout)

    def test_core_cli_imports_without_site_packages(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-S", str(CLI), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("backed by ADB", completed.stdout)

    def test_removed_wrapper_prints_direct_replacement(self) -> None:
        completed = subprocess.run(
            [sys.executable, "-S", str(CLI), "press", "HOME"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("input keyevent", completed.stderr)

        swipe = subprocess.run(
            [sys.executable, "-S", str(CLI), "swipe"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(swipe.returncode, 2)
        self.assertIn("android-use gesture drag", swipe.stderr)
        self.assertIn("input swipe", swipe.stderr)

    def test_gesture_argument_validation_without_site_packages(self) -> None:
        negative_duration = subprocess.run(
            [sys.executable, "-S", str(CLI), "gesture", "pinch", "--scale", "2.0", "--duration", "-100ms"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(negative_duration.returncode, 2)

        missing_to = subprocess.run(
            [sys.executable, "-S", str(CLI), "gesture", "pan", "--from", "100,200"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.assertEqual(missing_to.returncode, 2)

        from android_use.cli_parser import build_parser

        parsed_rotate = build_parser().parse_args(
            ["gesture", "rotate", "--angle", "-45", "--duration", "450ms"]
        )
        self.assertEqual(parsed_rotate.gesture_action, "rotate")
        self.assertEqual(parsed_rotate.angle, -45.0)
        self.assertAlmostEqual(parsed_rotate.duration, 0.45)


if __name__ == "__main__":
    unittest.main()
