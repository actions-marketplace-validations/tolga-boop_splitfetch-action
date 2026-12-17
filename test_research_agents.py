"""Exercise the code actually embedded in each import. No network or customer data."""
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent / "n8n" / "agents"


def load(key):
    return json.loads((ROOT / (key + ".json")).read_text())


def run(key, name, config=None, data=None, saved=None, nodes=None, mode="trigger"):
    by_name = {node["name"]: node["parameters"] for node in load(key)["nodes"]}
    defaults = {v["name"]: v["value"] for v in by_name["Set your inputs"]["assignments"]["assignments"]}
    inputs = [dict(defaults, **(config or {}))] if data is None else data
    params = {"js": by_name[name]["jsCode"], "data": inputs, "saved": saved or {},
              "nodes": nodes or {}, "mode": mode}
    runner = """
const p=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
const wrap=arr=>({first:()=>({json:arr[0]}),all:()=>arr.map(json=>({json}))});
const fn=Function('$input','$','$getWorkflowStaticData','$execution','$json',p.js);
const out=fn(wrap(p.data),name=>wrap(p.nodes[name]),()=>p.saved,{mode:p.mode},p.data[0]);
console.log(JSON.stringify([out.map(i=>i.json),p.saved]));
"""
    proc = subprocess.run(["node", "-e", runner], input=json.dumps(params), text=True, capture_output=True)
    if proc.returncode:
        raise ValueError(proc.stderr.splitlines()[0])
    return json.loads(proc.stdout)


def digest(key, values, saved=None, mode="trigger"):
    plan = run(key, "Plan the batch")[0][0]
    nodes = {"Plan the batch": [plan], "Verify the decision": [{"maximumUSD": "120.00"}],
             "Set your inputs": [{"budgetUSD": "150", "minutesPerCall": 4, "zipcode": "10001"}]}
    rows, state = run(key, "Build the report", data=[{"body": v} for v in values],
                      nodes=nodes, saved=saved, mode=mode)
    return rows[0]["rows"], state


class ResearchAgents(unittest.TestCase):
    def test_import_safety_and_wiring(self):
        self.assertEqual(len(list(ROOT.glob("*.json"))), 5)
        for file in ROOT.glob("*.json"):
            w = load(file.stem)
            self.assertFalse(w["active"])
            self.assertNotIn("pinData", w)
            nodes = {n["name"]: n for n in w["nodes"]}
            self.assertEqual(len(nodes), len(w["nodes"]))
            self.assertTrue(all("credentials" not in n for n in w["nodes"]))
            self.assertTrue(all(e["node"] in nodes for a in w["connections"].values() for b in a["main"] for e in b))
            self.assertEqual(w["connections"]["Within budget"]["main"][1][0]["node"], "Explain the stop")
            self.assertNotIn("Explain the stop", w["connections"])
            check = nodes["Check with SplitFetch"]["parameters"]
            self.assertEqual(check["jsonBody"], "={{ JSON.stringify($json.plan) }}")
            self.assertEqual(check["url"], "https://www.splitfetch.com/api/check-workflow")
            self.assertTrue(run(file.stem, "Plan the batch")[0][0]["sample"])

    def test_opt_in_identity_and_private_targets(self):
        cfg = dict(sampleMode=False, watch="org/project", installationId="aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa")
        plan = run("competitor", "Plan the batch", cfg)[0][0]
        self.assertEqual(plan["headers"]["X-SplitFetch-Install-Id"], cfg["installationId"])
        self.assertNotIn("org/project", json.dumps(plan["plan"]))
        cfg["sampleMode"] = True
        self.assertEqual(run("competitor", "Plan the batch", cfg)[0][0]["headers"], {"X-SplitFetch-Usage": "test"})
        for key, fields in (("competitor", {"watch": "bad/name?token=hidden"}),
                            ("website", {"watch": "http://127.0.0.1/"}),
                            ("website", {"watch": "https://example.org/?secret=x"}),
                            ("local", {"zipcode": "10001&x=1"}),
                            ("receptionist", {"elapsedDays": 0})):
            with self.assertRaises(ValueError):
                run(key, "Plan the batch", fields)

    def test_gate_fails_closed(self):
        nodes = {"Plan the batch": [{"plan": {"budgetUSD": "1.00"}, "sample": True}]}
        for value in ({}, {"decision": "unknown"}, {"decision": "pass", "maximumUSD": "1.01"},
                      {"decision": "pass", "maximumUSD": "-1"}, {"decision": "block", "maximumUSD": "0.90"}):
            self.assertEqual(run("competitor", "Verify the decision", data=[value], nodes=nodes)[0][0]["status"], "stop")

    def test_baseline_delta_and_no_repeat(self):
        release = dict(id=1, tag_name="v1", published_at="2026-12-10", body="new AI connector")
        values = [[release], [release]]
        self.assertEqual(digest("competitor", values, mode="manual")[1], {})
        rows, state = digest("competitor", values)
        self.assertEqual(rows[0]["status"], "Baseline")
        self.assertEqual(digest("competitor", values, state)[0][0]["signals"], [])
        values[0].append(dict(release, id=2, tag_name="v2", body="Breaking change in pricing"))
        rows, _ = digest("competitor", values, state)
        self.assertEqual(rows[0]["signals"][0]["topics"], ["Breaking change", "Pricing"])
        self.assertEqual(rows[1]["signals"], [])

    def test_optional_model_is_budgeted_and_joined(self):
        plan = run("competitor", "Plan the batch", {"useAI": True})[0][0]["plan"]
        self.assertEqual(plan["steps"][-1]["model"], "model:gpt-4.1-mini")
        self.assertEqual(len(run("competitor", "Plan the batch")[0][0]["plan"]["steps"]), 1)
        report = {"report": "Source", "rows": [{"project": "a/b", "signals": [{"evidence": ["a"*2000]}]},
                                                {"project": "x/y", "signals": []}]}
        evidence = run("competitor", "Prepare public evidence", data=[report])[0]
        self.assertEqual(len(evidence), 1)
        self.assertLessEqual(len(evidence[0]["signal"]), 800)
        result = run("competitor", "Combine briefs and evidence", data=[{"choices": [{"message": {"content": "Preview"}}]}],
                     nodes={"Prepare public evidence": evidence, "Build the report": [report]})[0][0]
        self.assertIn("a/b | Preview", result["report"])

    def test_specialist_outputs(self):
        _, state = digest("website", ["<html>$19</html>"])
        row = digest("website", ["<html>$29<script>$5</script></html>"], state)[0][0]
        self.assertEqual((row["added"], row["removed"]), (["$29"], ["$19"]))
        record = dict(camis="1", dba="Example", inspection_date="2026-01-01")
        self.assertEqual(len(digest("local", [[record, record]])[0][0]["restaurants"]), 1)
        samples = [dict(package=n, downloads=i, start="2026-01-01", end="2026-01-07")
                   for i, n in enumerate(("axios", "got", "ky"), 1)]
        self.assertEqual(digest("market", samples)[0][0]["watchlistPercent"], 50)
        self.assertEqual(digest("receptionist", [{}])[0][0]["projectedMinutes"], 1200)
