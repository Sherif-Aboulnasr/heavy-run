import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

from heavy_run import dispatch, plan

HERE = Path(__file__).resolve().parent


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        self.data = json.loads((HERE / "example.json").read_text())
        self.mac, self.gpu = self.data["machines"]
        self.tests, self.build, self.render = self.data["jobs"]

    def test_priority_and_memory(self):
        before = copy.deepcopy(self.data)
        result = plan(self.data)
        self.assertEqual(self.data, before)
        self.assertEqual([(r["job"], r["start"]) for r in result["schedule"]],
                         [("build", 0), ("render", 0), ("tests", 60)])
        self.assertEqual(result["waiting_at_start"]["tests"]["mac"], "short on ram_mb")
        self.assertFalse(result["blocked"])

    def test_capacity_and_stable_order(self):
        self.mac["ram_mb"] = 10240
        self.tests["priority"] = 0
        self.assertEqual([r["job"] for r in plan(self.data)["schedule"] if not r["start"]],
                         ["tests", "build", "render"])

    def test_simultaneous_resources_return(self):
        self.mac["ram_mb"] = 10240
        self.tests["seconds"] = 60
        self.data["jobs"].append(dict(self.tests, id="link", cores=6, ram_mb=10240))
        self.assertEqual(plan(self.data)["schedule"][-1]["start"], 60)

    def test_unavailable_and_missing_capability(self):
        self.mac["age_s"] = 91
        self.gpu["online"] = False
        result = plan(self.data)
        self.assertFalse(result["schedule"])
        self.assertEqual(result["blocked"]["tests"], {"mac": "stale snapshot", "gpu": "offline"})

    def test_gpu_is_exclusive(self):
        self.data["jobs"].append(dict(self.render, id="render2"))
        self.assertEqual(plan(self.data)["schedule"][-1]["start"], 120)

    def test_invalid_requests(self):
        for change in [dict(cores=True), dict(seconds=0), dict(ram_mb=-1),
                       dict(id="tests"), dict(command="ignored"), dict(requires="swift")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                plan(dict(self.data, jobs=[self.tests, dict(self.build, **change)]))

    def test_dispatch_preflights_every_pair(self):
        seen = []
        approved = {("mac", "build"): lambda: seen.append("build")}
        with self.assertRaises(ValueError):
            dispatch(self.data, approved)
        self.assertFalse(seen)
        approved["gpu", "render"] = lambda: "frame"
        with self.assertRaises(ValueError):
            dispatch(self.data, approved, workers=1)
        self.assertFalse(seen)
        self.assertEqual(dispatch(self.data, approved), {("mac", "build"): None, ("gpu", "render"): "frame"})
        self.assertEqual(seen, ["build"])

    def test_cli(self):
        for data, status in [(json.dumps(self.data), 0), ('{"jobs": [], "jobs": []}', 2),
                             ('{}', 2), (json.dumps(dict(self.data, machines=[self.gpu])), 1)]:
            with self.subTest(data=data):
                result = subprocess.run([sys.executable, "-B", str(HERE / "heavy_run.py"),
                                         "-", "--explain", "tests", "--json"],
                                        input=data, capture_output=True, text=True)
                self.assertEqual(result.returncode, status, result.stderr)
                if status == 0:
                    rows = json.loads(result.stdout)["schedule"]
                    self.assertEqual([row["job"] for row in rows], ["tests"])


if __name__ == "__main__":
    unittest.main()
