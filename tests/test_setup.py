import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import setup as plugin_setup


class SetupTests(unittest.TestCase):
    def test_merge_retains_new_machine_settings(self):
        current = {
            "dock": {"position": "bottom"},
            "idle": {"lock": 900},
            "bar": {"layout": {"right": [{"id": "omarchy.tray"}, {"id": "omarchy.audio"}]}},
        }
        saved = {
            "right": [
                {"id": "omarchy.tray"},
                {"id": "local.anp-journaal"},
                {"id": "local.brownnoise"},
                {"id": "omarchy.audio"},
            ]
        }
        result = plugin_setup.merge_layout(current, saved, {"local.anp-journaal", "local.brownnoise"})
        self.assertEqual(
            [x["id"] for x in result["bar"]["layout"]["right"]],
            ["omarchy.tray", "local.anp-journaal", "local.brownnoise", "omarchy.audio"],
        )
        self.assertEqual(result["idle"], {"lock": 900})
        self.assertEqual(result["dock"], {"position": "bottom"})

    def test_existing_and_symlink_paths_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            existing = root / "existing"
            existing.write_text("user data")
            with self.assertRaises(RuntimeError):
                plugin_setup.check_destinations([existing])
            (root / "link").symlink_to(root, target_is_directory=True)
            with self.assertRaises(RuntimeError):
                plugin_setup.check_destinations([root / "link/new-file"])

    def test_brownnoise_unit_escapes_specifiers(self):
        text = plugin_setup.brownnoise_unit(Path("/home/other %/$user/config"), Path("/home/other/cache"))
        self.assertNotIn("/home/rrk", text)
        self.assertIn("%%/$$user", text)
        self.assertIn("UMask=0077", text)

    def test_end_to_end_isolated_install(self):
        with tempfile.TemporaryDirectory(prefix="omarchy-plugins-e2e-") as tmp:
            root = Path(tmp)
            env = os.environ.copy()
            env["HOME"] = str(root / "home")
            env["XDG_CONFIG_HOME"] = str(root / "home/.config")
            env["XDG_DATA_HOME"] = str(root / "home/.local/share")
            env["XDG_CACHE_HOME"] = str(root / "home/.cache")
            Path(env["HOME"]).mkdir(parents=True)

            # Dry-run first
            dry = subprocess.run(
                [sys.executable, str(REPO / "setup.py"), "--skip-integrations"],
                env=env, text=True, capture_output=True,
            )
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertFalse((Path(env["XDG_CONFIG_HOME"]) / "omarchy/plugins/local.anp-journaal").exists())

            # Real apply in isolated HOME
            apply_res = subprocess.run(
                [sys.executable, str(REPO / "setup.py"), "--apply", "--skip-integrations"],
                env=env, text=True, capture_output=True,
            )
            self.assertEqual(apply_res.returncode, 0, apply_res.stdout + apply_res.stderr)

            cfg = Path(env["XDG_CONFIG_HOME"])
            for pid in plugin_setup.ALL_PLUGINS:
                self.assertTrue((cfg / "omarchy/plugins" / pid / "manifest.json").is_file(), f"Missing {pid}")
            self.assertTrue((cfg / "omarchy/plugins/local.anp-journaal/soundbar_output.py").is_file())
            self.assertTrue((Path(env["HOME"]) / ".local/bin/anp-journaal").is_file())
            self.assertTrue((cfg / "systemd/user/omarchy-brownnoise.service").is_file())

            radio = json.loads((cfg / "anp-journaal/config.json").read_text())
            self.assertFalse(radio["alarm_enabled"])

            bn = json.loads((cfg / "omarchy/brownnoise.json").read_text())
            self.assertEqual(len(bn["token"]), 48)

            shell = json.loads((cfg / "omarchy/shell.json").read_text())
            right_ids = [item["id"] for item in shell["bar"]["layout"]["right"]]
            for pid in plugin_setup.ALL_PLUGINS:
                self.assertIn(pid, right_ids)


if __name__ == "__main__":
    unittest.main()
