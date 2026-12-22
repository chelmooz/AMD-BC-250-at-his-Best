"""Tests de chargement de la config utilisateur par les modules et de SC2337."""

import unittest
from pathlib import Path

from helpers import ROOT, run_bash, sandbox_run_sh

CONFIG_TEXT = """\
BIOS_TARGET_VRAM_MB=1024
CPU_UNLOCK_FORCE_NON_STANDARD_MASK=1
GPU_CU_MODE="factory"
CPU_FREQ_MHZ=3725
GPU_FREQ_MHZ=2200
ZSWAP_MAX_POOL_PERCENT=42
"""

CASES = [
    ("02-bios-uefi", "BIOS_TARGET_VRAM_MB", "1024"),
    ("03-cpu-core-unlock", "CPU_UNLOCK_FORCE_NON_STANDARD_MASK", "1"),
    ("04-gpu-cu-unlock", "GPU_CU_MODE", "factory"),
    ("05-cpu-overclock", "CPU_FREQ_MHZ", "3725"),
    ("06-gpu-governor", "GPU_FREQ_MHZ", "2200"),
    ("07-system-tuning", "ZSWAP_MAX_POOL_PERCENT", "42"),
    ("09-validation", "CPU_FREQ_MHZ", "3725"),
]


class ConfigLoadingTests(unittest.TestCase):
    def make_sandbox(self):
        sandbox = sandbox_run_sh()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name)
        config_dir = root / "config"
        config_dir.mkdir()
        (config_dir / "bc250-beast.conf").write_text(CONFIG_TEXT, encoding="utf-8")
        return root

    def test_conf_value_used_before_first_module_variable(self):
        root = self.make_sandbox()
        for module_id, variable, expected in CASES:
            with self.subTest(module=module_id, variable=variable):
                lines = (ROOT / "modules" / module_id / "run.sh").read_text(encoding="utf-8").splitlines()
                source_idx = next(
                    i for i, line in enumerate(lines)
                    if 'source "${BC250_ROOT}/lib/common.sh"' in line
                )
                first_use = next(
                    i for i, line in enumerate(lines)
                    if "${" + variable + ":-" in line
                )
                load_idx = next(
                    (i for i in range(source_idx + 1, first_use) if lines[i].strip() == "load_config"),
                    None,
                )
                self.assertIsNotNone(load_idx, f"{module_id} n'appelle pas load_config avant {variable}")
                # Exécute uniquement source common.sh + l'appel load_config du module,
                # puis lit la variable : aucune commande matérielle ni réseau.
                probe_lines = [lines[source_idx], lines[load_idx]]
                probe_lines.append(f'printf "%s\\n" "${{{variable}}}"')
                probe = root / f"probe-{module_id}.sh"
                probe.write_text("\n".join(probe_lines) + "\n", encoding="utf-8")
                proc = run_bash(f'export BC250_ROOT="{root}"; bash "{probe}"')
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(proc.stdout.strip(), expected)

    def test_modules_without_config_need_no_load_config(self):
        for module_id in ("00-preflight", "01-cooling-power", "08-extras"):
            with self.subTest(module=module_id):
                text = (ROOT / "modules" / module_id / "run.sh").read_text(encoding="utf-8")
                self.assertNotIn("load_config", text)
                self.assertNotIn("${CPU_", text)
                self.assertNotIn("${GPU_", text)
                self.assertNotIn("${ZSWAP_", text)

    def test_install_sh_sc2337(self):
        install_sh = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn("grep -q . < <(swapon --show 2>/dev/null)", install_sh)
        self.assertNotIn("swapon --show 2>/dev/null | grep -q", install_sh)
        proc = run_bash(f'shellcheck "{ROOT / "install.sh"}"')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
