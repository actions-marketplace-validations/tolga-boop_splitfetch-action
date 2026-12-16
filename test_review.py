import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from review import review

ROOT = Path(__file__).resolve().parent


def plan(price, cap="50"):
    return dict(jobs=1000, budgetUSD=cap, retries=0,
                steps=[dict(unitUSD=price, calls=1, retries=0)])


class CostReview(unittest.TestCase):
    def test_delta_and_tighter_cap(self):
        for cap in ("200", "40"):
            decision, delta, message = review.compare(plan("0.048"), plan("0.127", cap))
            self.assertEqual((decision, delta), ("block", "79.00"))
            self.assertIn("+164.6%", message)
        self.assertEqual(review.compare(plan("0.048"), plan("0.01"))[:2], ("pass", "-38.00"))

    def test_unavailable(self):
        p = plan("0.001")
        p["steps"] = [dict(model="model:gpt-5.5", input=10, output=10, calls=1)]
        calls = []
        with self.assertRaises(ValueError):
            review.compare(p, p, lambda k: calls.append(k) or [])
        self.assertEqual(calls, ["model"])
        p["steps"][0]["snapshot"] = {}
        with self.assertRaises(ValueError):
            review.compare(p, p, lambda k: self.fail("snapshot accepted"))

    def test_fork_has_no_writes(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY="a/b"), patch.object(subprocess, "check_output") as gh:
            review.comment({"head":{"repo":{"full_name":"x/y"}}}, "pass")
            gh.assert_not_called()

    def test_comment_upsert(self):
        pr = {"number":4,"head":{"repo":{"full_name":"a/b"}}}
        for response, method in [(b"", "POST"), (b"1234", "PATCH")]:
            with patch.dict(os.environ, GITHUB_REPOSITORY="a/b"), patch.object(
                    subprocess, "check_output", side_effect=[response,b""]) as gh:
                review.comment(pr, "pass")
                self.assertIn(method, gh.call_args.args[0])
                self.assertIn("github-actions[bot]", gh.call_args_list[0].args[0][-1])

    def test_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args):
                return subprocess.check_output(["git",*args], cwd=tmp, text=True).strip()
            git("init","-q")
            def commit(content):
                Path(tmp,"workflow.json").write_text(content)
                git("add","workflow.json")
                git("-c","user.name=fixture","-c","user.email=test@example.invalid","commit","-qm","plan")
                return {"sha":git("rev-parse","HEAD")}
            base = commit(json.dumps(plan("0.048")))
            for content, expected in [(json.dumps(plan("0.127","200")),"block"),
                                      (json.dumps(plan("0.04")),"pass"),
                                      ('{"jobs":1,"jobs":2}',"unknown")]:
                head = commit(content)
                Path(tmp,"event").write_text(json.dumps({"pull_request":{"base":base,"head":head}}))
                Path(tmp,"workflow.json").write_text("ignored working copy")
                Path(tmp,"splitfetch.py").write_text("raise SystemExit(77)")
                env = dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_EVENT_NAME="pull_request",
                           PLAN_PATH="workflow.json", GITHUB_OUTPUT="out", GITHUB_STEP_SUMMARY="summary",
                           POST_REVIEW="false")
                run = subprocess.run([sys.executable,"-I",str(ROOT/"review/review.py")],
                                     cwd=tmp, env=env, capture_output=True)
                self.assertEqual(run.returncode, int(expected!="pass"),run.stderr)
                self.assertEqual(Path(tmp,"out").read_text().splitlines()[-2],"decision="+expected)

    def test_templates(self):
        paths=list((ROOT/"n8n").glob("*.json"))
        self.assertEqual(len(paths),5)
        for path in paths:
            w=json.loads(path.read_text())
            self.assertFalse(w["active"])
            http=[n for n in w["nodes"] if n["type"].endswith(".httpRequest")]
            self.assertEqual(len(http),1)
            self.assertEqual(http[0]["parameters"]["url"],"https://www.splitfetch.com/api/check-workflow")
            self.assertNotIn("credentials",http[0])
            self.assertEqual([r[0]["node"] for r in w["connections"]["Within budget"]["main"]],
                             ["Approved estimate","Stop before spending"])
