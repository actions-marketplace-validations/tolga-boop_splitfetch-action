"""Read committed JSON only. Never import code from the pull request."""
import json
import os
import re
import runpy
import subprocess
import sys
from decimal import Decimal, localcontext
from pathlib import Path

sf = runpy.run_path(str(Path(__file__).resolve().parents[1] / "splitfetch.py"))


def load_plan(sha, path):
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or not re.fullmatch(
        r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*\.json", path
    ) or set(path.split("/")) & {".", ".."}:
        raise ValueError()
    ref = f"{sha}:{path}"

    def read(flag):
        return subprocess.check_output(["git", "cat-file", flag, ref],
                                       stderr=subprocess.DEVNULL, timeout=15)

    if int(read("-s")) > 32768:
        raise ValueError()
    return json.loads(read("blob"), object_pairs_hook=sf["unique"], parse_float=sf["exact_float"])


def compare(base, head, fetch=sf["fetch_rates"]):
    kinds = set()
    for plan in (base, head):
        if not isinstance(plan["steps"], list) or not 1 <= len(plan["steps"]) <= 30:
            raise ValueError()
        for step in plan["steps"]:
            if not isinstance(step, dict) or "snapshot" in step:
                raise ValueError()
            kinds.update({"tool", "model"}.intersection(step))
    feed = {kind + "s": fetch(kind) for kind in sorted(kinds)}
    results = [sf["check_workflow"](plan, feed=feed) for plan in (base, head)]
    if any(r["decision"] not in ("pass", "block") for r in results):
        raise ValueError()
    before, after = results
    with localcontext() as ctx:
        ctx.prec = 64
        old, new = [Decimal(r["maximumUSD"]) for r in results]
        caps = [Decimal(str(p["budgetUSD"])) for p in (base, head)]
        limit = min(caps)
        delta = new - old
        percent = f" ({delta * 100 / old:+.1f}%)" if old else ""
        decision = "pass" if new <= limit else "block"
        message = "\n".join([
            f"## SplitFetch cost review · {decision.upper()}",
            "", "| USD per batch | Base | Proposed |", "|---|---:|---:|",
            f"| Jobs | {base['jobs']} | {head['jobs']} |",
            f"| Normal | {before['normalUSD']} | {after['normalUSD']} |",
            f"| Maximum | {old:f} | {new:f} |",
            f"| Budget | {caps[0]:f} | {caps[1]:f} |", "",
            f"Maximum change **{delta:+f} USD{percent}**. The lower budget applies ({limit:f} USD).",
            (f"Reduce the estimate by {new-limit:f} USD to pass." if new > limit else
             f"Remaining headroom is {limit-new:f} USD."),
            "", "Estimates include configured retry limits. No jobs ran.",
        ])
        return decision, format(delta, "f"), message


def comment(pr, message):
    repo = os.environ["GITHUB_REPOSITORY"]
    if pr["head"]["repo"]["full_name"] != repo:
        return
    marker = "<!-- splitfetch-cost-review-v1 -->"
    path = f"repos/{repo}/issues/{int(pr['number'])}/comments"

    def api(*args):
        return subprocess.check_output(["gh", "api", *args], timeout=30)

    ids = api(path, "--paginate", "--jq",
              f'.[] | select(.user.login=="github-actions[bot]" and (.body|startswith("{marker}"))) | .id')
    if ids.strip():
        path = f"repos/{repo}/issues/comments/{int(ids.splitlines()[0])}"
    api(path, "-X", "PATCH" if ids.strip() else "POST", "-f", "body="+marker+"\n"+message)


def main():
    pr = None
    try:
        if os.environ["GITHUB_EVENT_NAME"] != "pull_request":
            raise ValueError()
        pr = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())["pull_request"]
        decision, delta, message = compare(*[
            load_plan(pr[side]["sha"], os.environ["PLAN_PATH"]) for side in ("base", "head")
        ])
    except Exception:
        decision, delta = "unknown", ""
        message = ("## SplitFetch cost review · UNKNOWN\n\nCheck both commits are available "
                   "with fetch-depth 0, both plans are valid JSON without saved prices, "
                   "and current rates are available. Approval withheld.")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as report:
        print(message, file=report)
    with open(os.environ["GITHUB_OUTPUT"], "a") as output:
        print(f"decision={decision}\ndeltaUSD={delta}", file=output)
    print(message)
    if pr and os.environ.get("POST_REVIEW") == "true":
        comment(pr, message)
    return int(decision != "pass")


if __name__ == "__main__":
    sys.exit(main())
