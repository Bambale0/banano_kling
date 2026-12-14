"""Check that the required workflow propagates subset failures."""

import unittest
from pathlib import Path

WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")


class WorkflowTests(unittest.TestCase):
    def test_compare_from_base_before_install(self):
        lint = WORKFLOW.split("  lint:", 1)[1].split("\n  test:", 1)[0]
        self.assertIn("fetch-depth: 0", lint)
        self.assertIn("github.event.pull_request.base.sha || github.event.before", lint)
        self.assertIn('git show "$BASE_SHA:scripts/ci/ugc_baseline.py"', lint)
        self.assertIn('python -I - "$BASE_SHA" "$GITHUB_SHA"', lint)
        self.assertLess(lint.index("id: ugc_baseline"), lint.index("id: dependencies"))

    def test_recorded_outputs_require_ugc_steps(self):
        for step in ("ugc_baseline", "ugc_index", "ugc_backend_upload", "ugc_browser_upload"):
            with self.subTest(step=step):
                self.assertIn(f"id: {step}\n", WORKFLOW)
                self.assertIn(step.upper() + ": ${{ steps." + step + ".outcome }}", WORKFLOW)
                self.assertIn(f'[ "${step.upper()}" = success ]', WORKFLOW)

    def test_jobs_do_not_continue_after_failed_required_job(self):
        for name, dependencies in (
            ("test", ("lint",)),
            ("miniapp_e2e", ("lint", "test")),
            ("docker_image", ("lint", "test", "miniapp_e2e")),
        ):
            condition = WORKFLOW.split(f"\n  {name}:", 1)[1].split("timeout-minutes:", 1)[0]
            for dependency in dependencies:
                with self.subTest(job=name, dependency=dependency):
                    self.assertIn(f"needs.{dependency}.result == 'success'", condition)
                    self.assertIn(f"needs.{dependency}.outputs.passed == 'true'", condition)

    def test_current_artifacts_are_required_before_docker_and_status(self):
        verify = WORKFLOW.split("\n  ugc_evidence:", 1)[1].split("\n  docker_image:", 1)[0]
        self.assertIn("contents: read", verify)
        self.assertNotIn(": write", verify)
        self.assertEqual(verify.count("artifact-ids:"), 2)
        for job in ("test", "miniapp_e2e"):
            self.assertIn("needs." + job + ".outputs.evidence_id", verify)
        docker = WORKFLOW.split("\n  docker_image:", 1)[1].split("timeout-minutes:", 1)[0]
        self.assertIn("needs.ugc_evidence.result == 'success'", docker)
        self.assertIn("UGC_RESULT: ${{ needs.ugc_evidence.result }}", WORKFLOW)
        self.assertIn('[ "$UGC_RESULT" = success ]', WORKFLOW)
