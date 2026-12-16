import re
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github' / 'workflows' / 'update-nixpkgs.yml'


class UpdateNixpkgsWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_weekly_schedule_and_dry_run_default(self):
        self.assertIn("cron: '15 6 * * 1'", self.text)
        self.assertIn('workflow_dispatch:', self.text)
        self.assertRegex(self.text, r'dry-run:\n(?:\s+.*\n)*?\s+default:\s*true')

    def test_all_uses_actions_are_sha_pinned(self):
        uses = re.findall(r'^\s*-?\s*uses:\s*(\S+)', self.text, re.M)
        self.assertGreaterEqual(len(uses), 5)
        for ref in uses:
            self.assertRegex(
                ref,
                r'^[^@]+@[0-9a-f]{40}$',
                f'Action reference is not pinned to a 40-char commit SHA: {ref}',
            )

    def test_least_privilege_permissions_and_isolated_branch(self):
        self.assertIn('\npermissions: {}\n', self.text)
        self.assertIn('branch="auto/update-nixpkgs"', self.text)
        self.assertNotIn('auto/track-sources', self.text)
        self.assertNotIn('gh pr merge', self.text)

    def test_pr_template_has_required_sections_and_only_updates_nixpkgs(self):
        self.assertIn('nix flake update nixpkgs', self.text)
        self.assertIn('### Tested', self.text)
        self.assertIn('### Risk', self.text)


if __name__ == '__main__':
    unittest.main()
