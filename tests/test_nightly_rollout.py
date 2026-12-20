"""The Nightly channel builds testing images once a day (Ryan, 20 Dec 2026)."""
from pathlib import Path
import unittest

import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / '.github/workflows/auto-chain-rollout.yml'


class NightlyRolloutTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()
        self.flow = yaml.load(self.text, Loader=yaml.BaseLoader)

    def test_daily_schedule_dispatches_images_without_the_opt_in_var(self):
        self.assertEqual(len(self.flow['on']['schedule']), 1)
        job = self.flow['jobs']['nightly-images']
        self.assertEqual(job['if'], "github.event_name == 'schedule' && github.ref == 'refs/heads/main'")
        self.assertNotIn('AUTO_BUILD_IMAGES ==', job['if'])
        self.assertIn('-f desktop="$desktop" -f channel=testing', self.text)

    def test_nightly_only_dispatches_profiles_without_a_payload_since_the_snapshot(self):
        run = self.flow['jobs']['nightly-images']['steps'][0]['run']
        self.assertIn('select(.publishedAt >= $since)', run)
        self.assertIn('cache-testing-[0-9]{8}', run)
        self.assertIn('gh release list', run)

    def test_payload_chains_for_bot_dispatched_images_or_the_opt_in_var(self):
        gate = self.flow['jobs']['dispatch-payload']['if']
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", gate)
        self.assertIn("triggering_actor.login == 'github-actions[bot]'", gate)
        images_gate = self.flow['jobs']['dispatch-images']['if']
        self.assertIn("vars.AUTO_BUILD_IMAGES == 'true'", images_gate)


if __name__ == '__main__':
    unittest.main()
