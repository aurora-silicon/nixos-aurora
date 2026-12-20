"""The Nightly channel builds testing images once a day (Ryan, 20 Dec 2026)."""
from pathlib import Path
import re
import unittest

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/auto-chain-rollout.yml'


class NightlyRolloutTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def job(self, name):
        # The job body runs from its header to the next top-level job header.
        match = re.search(r'^  ' + re.escape(name) + r':\n(.*?)(?=^  [a-z-]+:\n|\Z)', self.text, re.M | re.S)
        self.assertIsNotNone(match, name)
        return match[1]

    def test_daily_schedule_dispatches_images_without_the_opt_in_var(self):
        self.assertEqual(self.text.count("- cron: '30 15 * * *'"), 1)
        job = self.job('nightly-images')
        self.assertIn("if: github.event_name == 'schedule' && github.ref == 'refs/heads/main'", job)
        self.assertNotIn('AUTO_BUILD_IMAGES ==', job)
        self.assertIn('-f desktop="$desktop" -f channel=testing', self.text)

    def test_nightly_only_dispatches_profiles_without_a_payload_since_the_snapshot(self):
        run = self.job('nightly-images')
        self.assertIn('select(.publishedAt >= $since)', run)
        self.assertIn('cache-testing-[0-9]{8}', run)
        self.assertIn('gh release list', run)

    def test_payload_chains_for_bot_dispatched_images_or_the_opt_in_var(self):
        gate = self.job('dispatch-payload')
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", gate)
        self.assertIn("triggering_actor.login == 'github-actions[bot]'", gate)
        images_gate = self.job('dispatch-images')
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", images_gate)


if __name__ == '__main__':
    unittest.main()
