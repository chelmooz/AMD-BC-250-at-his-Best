"""Helpers partagés entre les tests hors ligne et réseau de bc250-beast."""

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN_SH = ROOT / "modules" / "06-gpu-governor" / "run.sh"
FIXTURE_DEFAULT_CONFIG = ROOT / "tests" / "fixtures" / "default-config.toml"
TAG = "v0.4.15"
TAG_COMMIT = "34cea69cdf617d1ad05edc71c4c61df501a13c8e"
GOVERNOR_URL = "https://github.com/filippor/cyan-skillfish-governor.git"

EXPECTED_SUBMODULES = {
    "vendor/bc250-core-unlock": "https://github.com/rw-r-r-0644/bc250-core-unlock.git",
    "vendor/bc250-cu-live-manager": "https://github.com/WinnieLV/bc250-cu-live-manager.git",
    "vendor/bc250-40cu-unlock": "https://github.com/duggasco/bc250-40cu-unlock.git",
    "vendor/bc250_smu_oc": "https://github.com/bc250-collective/bc250_smu_oc.git",
    "vendor/bc250-uefi-menu": "https://github.com/Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script.git",
}


def run_bash(
    body: str, env: dict | None = None, cwd: Path | None = None, timeout: int = 120
) -> subprocess.CompletedProcess[str]:
    """Exécute un fragment bash dans un environnement contrôlé (sans sudo ni matériel)."""
    full_env = os.environ.copy()
    if env:
        full_env.update({key: str(value) for key, value in env.items()})
    return subprocess.run(
        ["bash", "-c", body],
        cwd=str(cwd or ROOT),
        env=full_env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def sandbox_run_sh() -> tempfile.TemporaryDirectory[str]:
    """Prépare un BC250_ROOT temporaire avec lib/common.sh pour sourcer run.sh sans écrire dans le repo."""
    sandbox = tempfile.TemporaryDirectory(prefix="bc250-test-")
    root = Path(sandbox.name)
    (root / "lib").mkdir()
    (root / "logs").mkdir()
    (root / "lib" / "common.sh").write_bytes((ROOT / "lib" / "common.sh").read_bytes())
    return sandbox


def source_prefix(root: Path, conf_dir: Path, repo_dir: Path) -> str:
    return (
        f'export BC250_ROOT="{root}"; '
        f'export GOVERNOR_CONF_DIR="{conf_dir}"; '
        f'export GOVERNOR_BUILD_ROOT="{repo_dir.parent}"; '
        f'export DRY_RUN=1; '
        f'source "{RUN_SH}"; '
    )


def parse_gitmodules(path: Path) -> dict[str, dict[str, str]]:
    """Lit .gitmodules sous forme de sections/path/url."""
    sections: dict[str, dict[str, str]] = {}
    current = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            if current.startswith('submodule "') and current.endswith('"'):
                current = current[len('submodule "'):-1]
            sections[current] = {}
        elif "=" in line and current is not None:
            key, value = line.split("=", 1)
            sections[current][key.strip()] = value.strip()
    return sections


def assert_config_rs_format(src_path: Path) -> None:
    """Vérifie le format de configuration attendu dans src/config.rs du tag figé (tests uniquement)."""
    text = src_path.read_text(encoding="utf-8")
    assert '"throttling"' in text, "src/config.rs doit définir temperature.throttling"
    assert '"frequency"' in text, "src/config.rs doit exiger safe-points[].frequency"
    assert '"voltage"' in text, "src/config.rs doit exiger safe-points[].voltage"
    assert '"target-temperature"' not in text, "target-temperature ne doit pas être une clé reconnue"


def gitlink_entries() -> dict[str, str]:
    result = subprocess.run(
        ["git", "ls-files", "--stage", "--", "vendor"],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
        check=True,
    )
    entries: dict[str, str] = {}
    for line in result.stdout.splitlines():
        meta, path = line.split("\t", 1)
        mode, _sha, _stage = meta.split()
        if mode == "160000":
            entries[path] = _sha
    return entries
