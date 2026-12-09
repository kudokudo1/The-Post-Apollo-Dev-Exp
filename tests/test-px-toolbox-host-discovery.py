"""DX1 regression tests; no real container or host commands are executed."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module

tools = load("px_tools", "bin/px-tools")
resolver = load("px_resolve", "bin/px-resolve")


class HostDelegationTests(unittest.TestCase):
    def test_delegated_flatpak(self):
        record = tools.tool_record(name="flatpak", path="/usr/bin/flatpak",
            backend="native", environment="host", scope="system",
            invocation=["/usr/bin/flatpak"])
        payload = {"environments": [{"id": "host", "kind": "native",
            "status": "READY", "toolCount": 1}], "tools": [record]}
        proc = subprocess.CompletedProcess([], 0, json.dumps(payload), "")
        with patch.object(tools.subprocess, "run", return_value=proc) as run:
            env, records = tools.discover_delegated_host()
        self.assertIn("--host-only", run.call_args.args[0])
        self.assertEqual(env["toolCount"], 1)
        result = resolver.resolve({"tools": records}, "flatpak", "", "")
        self.assertEqual(result["status"], "FOUND")
        self.assertEqual(result["selected"]["invocation"],
            ["/usr/bin/flatpak-spawn", "--host", "/usr/bin/flatpak"])

    def test_host_failure_not_mislabeled(self):
        with patch.object(tools.subprocess, "run", side_effect=OSError("no host")):
            env, records = tools.discover_delegated_host()
        self.assertEqual(env["status"], "UNAVAILABLE")
        self.assertEqual(records, [])

    def test_toolbox_registry_does_not_scan_nested_container(self):
        with patch.object(tools, "inside_toolbox", return_value=True), \
             patch.object(tools, "discover_delegated_host", return_value=({"id": "host"}, [])), \
             patch.object(tools, "discover_current_toolbox", return_value=({"id": "toolbox:current"}, [])), \
             patch.object(tools, "discover_toolbox") as nested:
            result = tools.build_registry("")
        nested.assert_not_called()
        self.assertEqual(result["counts"]["total"], 0)

    def test_host_only_refuses_inside_container(self):
        with patch.object(tools, "inside_toolbox", return_value=True):
            with self.assertRaises(RuntimeError):
                tools.build_registry("", host_only=True)


if __name__ == "__main__":
    unittest.main()
