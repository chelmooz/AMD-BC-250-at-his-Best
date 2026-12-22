"""Tests hors ligne (aucun réseau, aucun sudo, aucun matériel)."""

import tomllib
import unittest
from pathlib import Path

from helpers import (
    EXPECTED_SUBMODULES,
    FIXTURE_DEFAULT_CONFIG,
    ROOT,
    RUN_SH,
    assert_config_rs_format,
    gitlink_entries,
    parse_gitmodules,
    run_bash,
    sandbox_run_sh,
    source_prefix,
)


class GovernorConfigOfflineTests(unittest.TestCase):
    def make_sandbox(self):
        sandbox = sandbox_run_sh()
        self.addCleanup(sandbox.cleanup)
        return Path(sandbox.name)

    def render(self, temp: int, freq: int, volt: str, cfg: Path = FIXTURE_DEFAULT_CONFIG):
        root = self.make_sandbox()
        prefix = source_prefix(root, root / "etc", root / "repo")
        return run_bash(f'{prefix}governor_render_config {temp} {freq} "{volt}" "{cfg}"')

    def write_config(self, temp: int, freq: int, volt: str, existing: str | None,
                     cfg: Path = FIXTURE_DEFAULT_CONFIG):
        root = self.make_sandbox()
        conf_dir = root / "etc"
        conf_dir.mkdir()
        conf_file = conf_dir / "config.toml"
        if existing is not None:
            conf_file.write_text(existing, encoding="utf-8")
        prefix = source_prefix(root, conf_dir, root / "repo").replace("export DRY_RUN=1; ", "")
        result = run_bash(f'{prefix}governor_write_config {temp} {freq} "{volt}" "{cfg}"')
        backups = sorted(conf_dir.glob("config.toml.bak.*"))
        return result, conf_file, backups

    def test_2000_mhz_empty_resolves_960_mv(self):
        proc = self.render(85, 2000, "")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = tomllib.loads(proc.stdout)
        self.assertEqual(data["temperature"], {"throttling": 85})
        self.assertNotIn("target-temperature", data)
        points = [(p["frequency"], p["voltage"]) for p in data["safe-points"]]
        self.assertEqual(points[-1], (2000, 960))
        self.assertTrue(all(set(p) == {"frequency", "voltage"} for p in data["safe-points"]))
        self.assertTrue(all(b[1] >= a[1] for a, b in zip(points, points[1:])))

    def test_2100_mhz_empty_fails_explicitly(self):
        proc = self.render(85, 2100, "")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("2100", proc.stderr)
        self.assertIn("default-config.toml", proc.stderr)

    def test_2100_mhz_1000_mv_is_valid(self):
        proc = self.render(85, 2100, "1000")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = tomllib.loads(proc.stdout)
        points = [(p["frequency"], p["voltage"]) for p in data["safe-points"]]
        self.assertEqual(points[-1], (2100, 1000))
        self.assertEqual(points[-2], (2000, 960))
        self.assertEqual(len(points), 9)

    def test_1300_mv_rejected(self):
        proc = self.render(85, 2000, "1300")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("1300", proc.stderr)
        self.assertIn("1150", proc.stderr)

    def test_450_mhz_rejected(self):
        proc = self.render(85, 450, "")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("450", proc.stderr)
        self.assertIn("500", proc.stderr)

    def test_invalid_inputs_leave_existing_config_intact(self):
        sentinel = "# config existante intacte\ntarget-temperature = 90\n"
        for freq, volt in [(450, ""), (2000, "1300"), (2500, "")]:
            with self.subTest(freq=freq, volt=volt):
                proc, conf_file, backups = self.write_config(85, freq, volt, sentinel)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(conf_file.read_text(encoding="utf-8"), sentinel)
                self.assertEqual(backups, [])

    def test_valid_write_creates_backup_and_toml(self):
        sentinel = "# config existante\n"
        proc, conf_file, backups = self.write_config(85, 2000, "", sentinel)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), sentinel)
        data = tomllib.loads(conf_file.read_text(encoding="utf-8"))
        self.assertEqual(data["temperature"]["throttling"], 85)
        self.assertEqual(data["safe-points"][-1], {"frequency": 2000, "voltage": 960})

    def test_tag_head_check(self):
        root = self.make_sandbox()
        repo = root / "governor"
        repo.mkdir()
        run_bash('git init -q && git config user.email t@t && git config user.name t '
                 '&& echo x > x && git add x && git commit -qm init', cwd=repo)
        head = run_bash("git rev-parse HEAD", cwd=repo).stdout.strip()
        prefix = source_prefix(root, root / "etc", repo.parent)
        ok = run_bash(
            f'{prefix}GOVERNOR_TAG_COMMIT="{head}"; governor_require_tag_head "{repo}"'
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = run_bash(
            f'{prefix}GOVERNOR_TAG_COMMIT="{"0" * 40}"; governor_require_tag_head "{repo}"'
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("attendu", bad.stderr)

    def test_config_rs_check_helper_rejects_bad_format(self):
        root = self.make_sandbox()
        fake = root / "config.rs"
        fake.write_text('config.get("target-temperature");\n', encoding="utf-8")
        with self.assertRaises(AssertionError):
            assert_config_rs_format(fake)

    def test_scripts_syntax_and_shellcheck(self):
        scripts = [ROOT / "install.sh", RUN_SH]
        for script in scripts:
            with self.subTest(script=script.name):
                self.assertEqual(run_bash(f'bash -n "{script}"').returncode, 0)
                proc = run_bash(f'shellcheck "{script}"')
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_gitmodules_matches_gitlinks(self):
        sections = parse_gitmodules(ROOT / ".gitmodules")
        gitlinks = gitlink_entries()
        self.assertEqual(set(sections), set(EXPECTED_SUBMODULES))
        self.assertEqual(set(gitlinks), set(EXPECTED_SUBMODULES))
        for path, url in EXPECTED_SUBMODULES.items():
            self.assertEqual(sections[path], {"path": path, "url": url})
        self.assertEqual(len(gitlinks), 5)

    def test_readmes_document_recurse_submodules(self):
        for name in ("README.md", "README.fr.md"):
            with self.subTest(readme=name):
                self.assertIn("--recurse-submodules", (ROOT / name).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
