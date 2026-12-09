"""Project action routing tests using a disposable home and harmless scripts."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.scripts = self.home / "Development/Post-Apollo-Browser/epiphany-51.3/scripts"
        self.scripts.mkdir(parents=True)
        self.env = dict(os.environ, HOME=str(self.home))
        for action in ("build", "deploy", "launch"):
            p = self.scripts / ("space-race-" + action)
            p.write_text("#!/bin/bash\nprintf '%s\\n' " + action + "\n")
            p.chmod(0o700)

    def invoke(self, *args):
        return subprocess.run(["bash", str(ROOT / "bin/px"), "project", *args],
            env=self.env, cwd=self.home, capture_output=True, text=True)

    def test_explicit_operations(self):
        for action in ("build", "deploy", "launch"):
            with self.subTest(action=action):
                result = self.invoke("space-race", action)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), action)

    def test_reject_invalid_targets(self):
        for args in [("other", "build"), ("space-race", "../build"),
                     ("space-race", "deploy", "extra"), ("space-race",)]:
            self.assertNotEqual(self.invoke(*args).returncode, 0)

    def test_missing_script(self):
        (self.scripts / "space-race-build").unlink()
        self.assertNotEqual(self.invoke("space-race", "build").returncode, 0)

    def test_registry(self):
        actions = json.loads((ROOT / "config/actions.json").read_text())["actions"]
        for op in ("build", "deploy", "launch"):
            records = [a for a in actions if a["id"] == "project.space-race." + op]
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["command"], ["project", "space-race", op])
            self.assertEqual(records[0]["mutation"], "local")

if __name__ == "__main__":
    unittest.main()
