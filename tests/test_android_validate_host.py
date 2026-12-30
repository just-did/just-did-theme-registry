"""Host parser acceptance failures: no emulator or adb access."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from android_validate import CLASS,METHODS,passed_methods

def transcript(methods=None):
    if methods is None: methods=sorted(METHODS)
    b=[]
    for method in methods:
        b.extend([f"INSTRUMENTATION_STATUS: class={CLASS}",f"INSTRUMENTATION_STATUS: test={method}","INSTRUMENTATION_STATUS_CODE: 1",
                  f"INSTRUMENTATION_STATUS: class={CLASS}",f"INSTRUMENTATION_STATUS: test={method}","INSTRUMENTATION_STATUS_CODE: 0"])
    return "\n".join(b+["OK (3 tests)","INSTRUMENTATION_CODE: -1"])

class AndroidGateHostTest(unittest.TestCase):
    def test_exact_three_completed_methods(self): self.assertEqual(passed_methods(transcript()),sorted(METHODS))
    def test_forged_success_without_methods(self):
        with self.assertRaises(RuntimeError): passed_methods("OK (3 tests)\nINSTRUMENTATION_CODE: -1")
    def test_duplicate_or_wrong_method(self):
        with self.assertRaises(RuntimeError): passed_methods(transcript([sorted(METHODS)[0]]*3))
        with self.assertRaises(RuntimeError): passed_methods(transcript(["fake"]+sorted(METHODS)[1:]))
    def test_failed_or_skipped_method(self):
        for code in ("-2","-3","-4"):
            with self.assertRaises(RuntimeError): passed_methods(transcript().replace("STATUS_CODE: 0",f"STATUS_CODE: {code}",1))
    def test_terminal_result_mandatory(self):
        with self.assertRaises(RuntimeError): passed_methods(transcript().replace("INSTRUMENTATION_CODE: -1","INSTRUMENTATION_CODE: 0"))
        with self.assertRaises(RuntimeError): passed_methods(transcript()+"\nFAILURES!!!")
