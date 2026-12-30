"""Static least-privilege wiring invariants; actual Actions execution is a separate gate."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1] / ".github/workflows"

class WorkflowSecurityTest(unittest.TestCase):
    def setUp(self):
        self.pre = (ROOT/"pr-preflight.yml").read_text(encoding="utf-8")
        self.core = (ROOT/"core-ci.yml").read_text(encoding="utf-8")
        self.release = (ROOT/"theme-release.yml").read_text(encoding="utf-8")
    def job(self, name):
        jobs=self.release.split("\njobs:\n",1)[1]
        match=re.search(rf"(?ms)^  {name}:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)",jobs)
        self.assertIsNotNone(match,name)
        return match.group(1)
    def test_action_pins_and_no_untrusted_trigger(self):
        for path in ROOT.glob("*.yml"):
            text=path.read_text(encoding="utf8")
            self.assertNotRegex(text,r"(?m)^\s*(repository_dispatch|workflow_run):")
            self.assertNotRegex(text,r"(?m)^\s*pull_request_target:")
            uses=re.findall(r"(?m)^\s*- uses: (\S+)",text)
            self.assertTrue(uses)
            for action in uses:
                self.assertRegex(action,r"^actions/(checkout|setup-python|upload-artifact|download-artifact)@[0-9a-f]{40}$")
            self.assertEqual(text.count("actions/checkout@"),text.count("persist-credentials: false"))
    def test_pr_only_base_and_no_secrets(self):
        self.assertIn("pull_request:",self.pre)
        self.assertIn("workflow_dispatch:",self.pre)
        self.assertIn("github.ref == 'refs/heads/main'",self.pre)
        self.assertIn("PR_NUMBER: ${{ github.event.pull_request.number || inputs.pr }}",self.pre)
        self.assertIn("contents: read",self.pre)
        self.assertNotIn("environment:",self.pre)
        self.assertNotIn("repository:",self.pre)
        self.assertIn("GH_TOKEN: ${{ github.token }}",self.pre)
        self.assertIn("ref: ${{ github.event.pull_request.base.sha || github.sha }}",self.pre)
        self.assertNotIn("head.sha",self.pre)
        self.assertNotIn("secrets.",self.pre)
        self.assertNotIn("contents: write",self.pre)
        self.assertIn("validate-pr --root .",self.pre)
    def test_core_ci_no_release_or_device_requirement(self):
        self.assertIn("python -B -m unittest discover -s tests -p 'test_*.py' -v",self.core)
        self.assertNotIn("secrets.",self.core)
        self.assertNotIn("contents: write",self.core)
        self.assertNotIn("android_validate.py",self.core)
    def test_release_secrets_and_permissions_separated(self):
        for name in ("prepare","android","reserve","freeze","record"):
            self.assertNotIn("secrets.",self.job(name),name)
        self.assertIn("environment: theme-signing",self.job("sign"))
        self.assertIn("secrets.THEME_OFFICIAL_PRIVATE_KEY",self.job("sign"))
        self.assertNotIn("APP_PRIVATE_KEY",self.job("sign"))
        self.assertIn("environment: theme-publishing",self.job("authorize"))
        self.assertIn("authorize-live",self.job("authorize"))
        self.assertIn("secrets.THEME_PUBLISHER_APP_PRIVATE_KEY",self.job("authorize"))
        self.assertNotIn("THEME_OFFICIAL_PRIVATE_KEY",self.job("authorize"))
        self.assertIn("environment: theme-publishing",self.job("publish"))
        self.assertIn("secrets.THEME_PUBLISHER_APP_PRIVATE_KEY",self.job("publish"))
        self.assertNotIn("THEME_OFFICIAL_PRIVATE_KEY",self.job("publish"))
        for name in ("prepare","android","authorize","sign","publish"):
            self.assertNotIn("contents: write",self.job(name),name)
        for name in ("reserve","freeze","record"):
            self.assertIn("contents: write",self.job(name),name)
    def test_real_android_gate_and_frozen_idempotent_promotion(self):
        self.assertIn("tools/android_validate.py",self.job("android"))
        self.assertIn("testsPassed",self.job("android"))
        self.assertIn("androidGateSha256",self.job("android"))
        self.assertIn("needs: [prepare, android, authorize]",self.job("reserve"))
        self.assertIn("needs.reserve.outputs.mode == 'new'",self.job("sign"))
        self.assertIn("needs.reserve.outputs.mode == 'new'",self.job("freeze"))
        self.assertIn("state-reserve",self.job("reserve"))
        self.assertIn("--authorization auth/auth.json --android-report android/android-report.json",self.job("reserve"))
        self.assertIn("cmp auth/auth.json authorization.json",self.job("reserve"))
        self.assertIn("sha256sum --check -",self.job("reserve"))
        self.assertIn("needs.authorize.outputs.report_b64",self.job("reserve"))
        self.assertIn("needs.android.outputs.report_sha256",self.job("reserve"))
        self.assertIn("state-freeze",self.job("freeze"))
        self.assertIn("state-published",self.job("record"))
        self.assertIn("needs.android.result == 'success'",self.job("publish"))
        self.assertIn("needs.authorize.result == 'success'",self.job("publish"))
        self.assertIn("needs.freeze.result == 'success'",self.job("publish"))
        self.assertIn("needs.freeze.result == 'skipped'",self.job("publish"))
        self.assertIn("needs.reserve.outputs.signed_artifact_id",self.job("publish"))
        self.assertIn("select(.expired == false)",self.job("publish"))
        self.assertIn("artifact-ids: ${{ steps.frozen.outputs.artifact_id }}",self.job("publish"))
        self.assertIn("run-id: ${{ steps.frozen.outputs.run_id }}",self.job("publish"))
        self.assertIn("cmp trusted/receipt.json approval.json",self.job("sign"))
        self.assertIn("--approval approval.json",self.job("sign"))
    def test_main_only_and_no_untrusted_shell_expansion(self):
        self.assertIn("paths: ['requests/**', '!requests/registrations/**', '!requests/.gitkeep']",self.release)
        self.assertIn("if: github.ref == 'refs/heads/main'",self.job("prepare"))
        self.assertIn("cancel-in-progress: false",self.release)
        for text in [p.read_text(encoding="utf8") for p in ROOT.glob("*.yml")]:
            # GitHub expressions must be passed as typed env/with/etc., never
            # interpolated into a shell command. Detect run-block indentation.
            for body in re.findall(r"(?m)^        run: \|\n((?:          [^\n]*\n|\n)*)",text):
                self.assertNotIn("${{",body)
        self.assertNotIn("git push",self.release)
    def test_android_and_catalog_are_isolated_and_never_run_for_pr(self):
        android=(ROOT/"android-smoke.yml").read_text(encoding="utf8")
        catalog=(ROOT/"catalog-refresh.yml").read_text(encoding="utf8")
        for text in (android,catalog):
            self.assertIn("if: github.ref == 'refs/heads/main'",text)
            self.assertNotIn("pull_request:",text)
            self.assertIn("workflow_dispatch:",text)
        self.assertNotIn("secrets.",android+catalog)
        self.assertNotIn("contents: write",android)
        self.assertIn("fixture.registry-smoke",android)
        self.assertIn("tools/android_validate.py",android)
        self.assertIn("testsPassed",android)
        self.assertIn("paths: ['developers/*.json','themes/*.json']",catalog)
        self.assertIn("refresh-catalog",catalog)
    def test_production_readiness_is_two_isolated_read_only_checks(self):
        text=(ROOT/"production-readiness.yml").read_text(encoding="utf8")
        self.assertIn("workflow_dispatch:",text)
        self.assertNotIn("pull_request:",text)
        self.assertNotIn("push:",text)
        self.assertIn("contents: read",text)
        self.assertNotIn("contents: write",text)
        self.assertEqual(text.count("if: github.ref == 'refs/heads/main'"),2)
        self.assertIn("options: [all, app, signing]",text)
        self.assertIn("inputs.checks == 'app'",text)
        self.assertIn("inputs.checks == 'signing'",text)
        app,signing=text.split("  signing:\n",1)
        self.assertIn("environment: theme-publishing",app)
        self.assertIn("vars.THEME_PUBLISHER_APP_CLIENT_ID",app)
        self.assertIn("secrets.THEME_PUBLISHER_APP_PRIVATE_KEY",app)
        self.assertNotIn("THEME_OFFICIAL_PRIVATE_KEY",app)
        self.assertIn("production_readiness.py app",app)
        self.assertIn("environment: theme-signing",signing)
        self.assertIn("secrets.THEME_OFFICIAL_PRIVATE_KEY",signing)
        self.assertNotIn("THEME_PUBLISHER_APP_PRIVATE_KEY",signing)
        self.assertIn("production_readiness.py signing",signing)
        for prohibited in ("sign-approved","state-reserve","state-freeze","state-published","registry_cli.py publish","git push","installation/access_tokens"):
            self.assertNotIn(prohibited,text)
    def test_one_off_private_acceptance_is_not_in_production_workflows(self):
        self.assertFalse((ROOT/"publisher-smoke.yml").exists())
        self.assertFalse((ROOT.parent.parent/"tools/integration_smoke.py").exists())
        for path in ROOT.glob("*.yml"):
            text=path.read_text(encoding="utf8")
            self.assertNotIn("theme-test-publishing",text)
            self.assertNotIn("THEME_TEST_PUBLISHER_APP_",text)
            self.assertNotIn("just-did-theme-publisher-test",text)
if __name__=="__main__":
    unittest.main()
