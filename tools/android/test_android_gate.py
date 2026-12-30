"""Host-side fail-closed checks only; not a substitute for Android execution."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / "android_validate.py"
spec = importlib.util.spec_from_file_location("android_validate", SCRIPT)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def raw_result(methods):
    lines = []
    for method in methods:
        lines.extend([
            "INSTRUMENTATION_STATUS: class=" + gate.CLASS,
            "INSTRUMENTATION_STATUS: test=" + method,
            "INSTRUMENTATION_STATUS_CODE: 0",
        ])
    return "\n".join(lines) + "\nOK (3 tests)\nINSTRUMENTATION_CODE: -1\n"


class AndroidGatePolicyTest(unittest.TestCase):
    def test_exact_completed_methods(self):
        self.assertEqual(sorted(gate.METHODS), gate.passed_methods(raw_result(gate.METHODS)))

    def test_success_summary_alone_cannot_pass(self):
        with self.assertRaises(RuntimeError):
            gate.passed_methods("OK (3 tests)\nINSTRUMENTATION_CODE: -1")

    def test_duplicate_or_wrong_test_cannot_pass(self):
        with self.assertRaises(RuntimeError):
            gate.passed_methods(raw_result([next(iter(gate.METHODS))]*3))
        with self.assertRaises(RuntimeError):
            gate.passed_methods(raw_result(["unrelated",*list(gate.METHODS)[:2]]))

    def test_failed_and_skipped_are_rejected(self):
        for code in (-1,-2,-3,-4):
            with self.subTest(code=code), self.assertRaises(RuntimeError):
                gate.passed_methods(raw_result(gate.METHODS)+f"INSTRUMENTATION_STATUS_CODE: {code}\n")

    def test_explicit_device_guard_fails_without_adb(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            package=root/"sample.jdtheme"
            with zipfile.ZipFile(package,"w") as zip_file:
                zip_file.writestr("manifest.json","{}")
            report=root/"report.json"
            process=subprocess.run([sys.executable,"-B",str(SCRIPT),"--package",str(package),
                                    "--android-dir",str(root),"--device","physical-device",
                                    "--report",str(report)],capture_output=True,text=True)
            self.assertNotEqual(process.returncode,0)
            self.assertEqual("failed", json.loads(report.read_text(encoding="utf8"))["status"])


if __name__ == "__main__":
    unittest.main()
