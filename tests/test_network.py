"""Tests réseau (clone amont tag v0.4.15, clone neuf + submodules)."""

import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from helpers import (
    EXPECTED_SUBMODULES,
    FIXTURE_DEFAULT_CONFIG,
    GOVERNOR_URL,
    ROOT,
    TAG,
    TAG_COMMIT,
    assert_config_rs_format,
    gitlink_entries,
    run_bash,
    sandbox_run_sh,
    source_prefix,
)


def safe_points(text: str) -> list[tuple[int, int]]:
    result = []
    freq = volt = None
    in_table = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("#"):
            continue
        if line == "[[safe-points]]":
            in_table = True
            freq = volt = None
            continue
        if line.startswith("["):
            in_table = False
            continue
        if not in_table or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key == "frequency":
            freq = int(value)
        elif key == "voltage":
            volt = int(value)
            if freq is not None:
                result.append((freq, volt))
                freq = volt = None
    return result


class NetworkTests(unittest.TestCase):
    def test_upstream_tag_head_and_format(self):
        with tempfile.TemporaryDirectory(prefix="bc250-upstream-") as tmp:
            repo = Path(tmp) / "cyan-skillfish-governor"
            clone = run_bash(f'git clone --quiet --branch {TAG} "{GOVERNOR_URL}" "{repo}"', timeout=180)
            self.assertEqual(clone.returncode, 0, clone.stderr)
            head = run_bash("git rev-parse HEAD", cwd=repo).stdout.strip()
            self.assertEqual(head, TAG_COMMIT)
            assert_config_rs_format(repo / "src" / "config.rs")

            upstream_cfg = repo / "default-config.toml"
            self.assertEqual(
                safe_points(upstream_cfg.read_text(encoding="utf-8", errors="replace")),
                safe_points(FIXTURE_DEFAULT_CONFIG.read_text(encoding="utf-8")),
            )

            with sandbox_run_sh() as sandbox:
                root = Path(sandbox)
                prefix = source_prefix(root, root / "etc", repo.parent)
                require_head = run_bash(f'{prefix}governor_require_tag_head "{repo}"')
                self.assertEqual(require_head.returncode, 0, require_head.stderr)
                parsed = run_bash(
                    f'{prefix}governor_render_config 85 2000 "" "{upstream_cfg}"'
                )
                self.assertEqual(parsed.returncode, 0, parsed.stderr)
                data = tomllib.loads(parsed.stdout)
                self.assertEqual(data["temperature"], {"throttling": 85})
                self.assertEqual(data["safe-points"][-1], {"frequency": 2000, "voltage": 960})
                self.assertNotIn("target-temperature", data)

    def test_fresh_clone_with_submodules(self):
        with tempfile.TemporaryDirectory(prefix="bc250-clone-") as tmp:
            target = Path(tmp) / "bc250-beast"
            clone = run_bash(
                f'git clone --quiet --recurse-submodules "{ROOT}" "{target}"', timeout=300
            )
            self.assertEqual(clone.returncode, 0, clone.stderr)
            for path, url in EXPECTED_SUBMODULES.items():
                folder = target / path
                self.assertTrue(folder.is_dir(), path)
                self.assertTrue(any(folder.iterdir()), f"{path} est vide")
                remote = run_bash("git config --get remote.origin.url", cwd=folder).stdout.strip()
                self.assertEqual(remote, url)
            expected_shas = gitlink_entries()
            for path, sha in expected_shas.items():
                actual = run_bash("git rev-parse HEAD", cwd=target / path).stdout.strip()
                self.assertEqual(actual, sha, path)
            self.assertEqual(
                subprocess.run(
                    ["git", "submodule", "update", "--init"],
                    cwd=str(target),
                    text=True,
                    capture_output=True,
                    timeout=300,
                ).returncode,
                0,
            )
            shutil.rmtree(target, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
