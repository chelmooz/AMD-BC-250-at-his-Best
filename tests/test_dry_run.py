"""Tests du mode DRY_RUN sans dépôt amont local et des URL de clone."""

import unittest
from pathlib import Path

from helpers import ROOT, run_bash, sandbox_run_sh, source_prefix


class DryRunAndReadmeTests(unittest.TestCase):
    def test_dry_run_without_default_config_is_noop(self):
        sandbox = sandbox_run_sh()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        conf_dir = root / "etc"
        conf_dir.mkdir()
        conf_file = conf_dir / "config.toml"
        sentinel = "# config existante\ntarget-temperature = 90\n"
        conf_file.write_text(sentinel, encoding="utf-8")
        missing_cfg = root / "absent" / "default-config.toml"

        prefix = source_prefix(root, conf_dir, root / "repo")
        proc = run_bash(
            f'{prefix}governor_write_config 85 2000 "" "{missing_cfg}"'
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("courbe", proc.stdout + proc.stderr)
        self.assertIn("prévisualisable", proc.stdout + proc.stderr)
        self.assertEqual(conf_file.read_text(encoding="utf-8"), sentinel)
        self.assertEqual(list(conf_dir.glob("config.toml.bak.*")), [])

    def test_readmes_use_real_clone_url(self):
        expected = (
            "git clone --recurse-submodules "
            "https://github.com/chelmooz/AMD-BC-250-at-his-Best.git bc250-beast"
        )
        for name in ("README.md", "README.fr.md"):
            with self.subTest(readme=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertIn(expected, text)
                self.assertNotIn("<URL-du-dépôt>", text)


if __name__ == "__main__":
    unittest.main()
