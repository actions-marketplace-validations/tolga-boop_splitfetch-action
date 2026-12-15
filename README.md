# SplitFetch workflow cost checker

Estimate the cost of an AI workflow before running it. Python 3.10+, no runtime dependencies or account. Export a plan from the [browser checker](https://splitfetch.com/workflow-cost-checker) or save this as workflow.json.

```json
{"jobs":1000,"budgetUSD":"20","retries":1,"steps":[{"unitUSD":"0.003","calls":2,"retries":1},{"unitUSD":"0.01","calls":1,"retries":0}]}
```

## Python

```sh
python -m pip install splitfetch
splitfetch-check workflow.json
```

```python
import json
from pathlib import Path
from splitfetch import check_workflow

result = check_workflow(json.loads(Path("workflow.json").read_text()))
if result["decision"] != "pass":
    raise SystemExit(result)
```

The example deliberately blocks. Normal cost is $16. With all step retries and one full job retry the maximum is $44. A $20 budget covers 454 jobs at that rate. Change the budget to "44" to pass. The CLI prints JSON and exits 0 for pass, 1 for block or 2 for unknown. Use python -m splitfetch or pipe JSON on stdin.

## GitHub Actions

Add this file under .github/workflows/ on an Ubuntu runner with Python 3.10+.

```yaml
name: Check AI costs
on: [pull_request, push]
permissions:
  contents: read
jobs:
  budget:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: tolga-boop/splitfetch-action@v1
        id: estimate
        with:
          workflow: workflow.json
          refresh: 'false'
```

Block and unknown fail the step. Outputs include decision, normalUSD, maximumUSD, extraUSD, overUSD and affordableJobs (empty for zero cost). The Action only prints totals and the decision. Use a JSON file within the workspace up to 1 MiB. Protect the workflow and budget file with review if relying on them for CI.

## Model and API pricing

Use [live.json](https://github.com/tolga-boop/splitfetch-action/blob/main/live.json) with `splitfetch-check live.json --refresh`, Python `check_workflow(plan, refresh=True)` or Action input `refresh: 'true'`. Refresh downloads the needed [model](https://splitfetch.com/api/model-rates) and [tool](https://splitfetch.com/api/tool-rates) catalogs from SplitFetch without sending your plan. Network errors or missing prices yield unknown. Offline checks trust your manual prices and saved snapshots. Snapshots expire after two hours.

Use 1–30 steps, 1–1,000,000 jobs and calls per job, and 0–100 retries at each level. Each step uses a USD string per call, model ID with input and output text tokens per call, or tool ID with billing units per call. Use positive integer token and unit counts up to 1,000,000. Supply budgetUSD and unitUSD as nonnegative strings with up to nine decimal places.

Estimates exclude taxes, extras and minimum purchases. Tool purchase minimums appear separately in Python and CLI results. No jobs are run or funds reserved.

## AI agent skill

Use this [workflow-cost-check skill](skills/workflow-cost-check/SKILL.md) with compatible agents to check budgets before bulk API and model calls.

```sh
npx skills add tolga-boop/splitfetch-action --skill workflow-cost-check
```

Connect the [read-only MCP server](https://splitfetch.com/agents#workflow) or use SplitFetch CLI 1.2+ from npm. Ask the agent to check the cost of 1,000 jobs under a $20 cap and compare allowed models with `optimize_workflow`. Model substitutions require review. The Python package and GitHub Action continue to check the plan you provide.
