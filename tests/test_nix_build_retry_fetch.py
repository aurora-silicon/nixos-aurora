"""scripts/nix-build-retry-fetch: a server error is retried, a mirror's content is used only under its own hash."""
import os
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "nix-build-retry-fetch"
HASH = "b" * 32
OUT = f"/nix/store/{HASH}-pnpm-deps"

NIX = r"""#!/bin/bash
echo "$*" >> "$FAKE_DIR/calls"
case "$1 ${2:-}" in
  "build "*) n=$(cat "$FAKE_DIR/n" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$FAKE_DIR/n"
    line=$(sed -n "${n}p" "$FAKE_DIR/plan"); [ "$line" = ok ] && exit 0
    echo "$line"; echo "error: Cannot build '/nix/store/@@-pnpm-deps.drv'."; exit 7 ;;
  "copy "*) [ -e "$FAKE_DIR/mirror" ] || exit 1
    while [ "$1" != --to ]; do shift; done; mkdir -p "$2$3" ;;
  "store add") cat "$FAKE_DIR/mirror" ;;
esac
""".replace("@@", "a" * 32)
QUERY = f"#!/bin/bash\necho {OUT}\n"


class RetryFetch(unittest.TestCase):
    def run_with(self, plan, mirror=None):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("nix", NIX), ("nix-store", QUERY)):
                tool = pathlib.Path(d, name)
                tool.write_text(text)
                tool.chmod(0o755)
            pathlib.Path(d, "plan").write_text("\n".join(plan) + "\n")
            if mirror:
                pathlib.Path(d, "mirror").write_text(mirror + "\n")
            env = dict(os.environ, PATH=f"{d}:" + os.environ["PATH"], FAKE_DIR=d, NIX_FETCH_DELAY="0")
            r = subprocess.run(["bash", str(SCRIPT), "x"], env=env, capture_output=True, text=True)
            return r, pathlib.Path(d, "calls").read_text().splitlines()

    def test_server_error_is_retried(self):
        r, calls = self.run_with(["[ERR_PNPM_FETCH_504] GET x", "ok"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("retrying in", r.stdout)

    def test_other_failures_return_at_once(self):
        r, calls = self.run_with(["syntax error", "ok"], OUT)
        self.assertEqual(r.returncode, 7)
        self.assertEqual(len(calls), 1)

    def test_mirror_with_the_right_content(self):
        r, calls = self.run_with(["[ERR_PNPM_FETCH_504] GET x", "ok"], OUT)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Fetched by hash", r.stdout)
        self.assertNotIn("retrying in", r.stdout)
        self.assertIn("store add --mode nar --hash-algo sha256 --name pnpm-deps", " ".join(calls))

    def test_mirror_with_other_content_is_not_used(self):
        r, calls = self.run_with(["[ERR_PNPM_FETCH_504] GET x"] * 3, f"/nix/store/{'c' * 32}-pnpm-deps")
        self.assertEqual(r.returncode, 7)
        self.assertIn("Wrong content", r.stdout)
        self.assertNotIn("Fetched by hash", r.stdout)


if __name__ == "__main__":
    unittest.main()
