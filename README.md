# SplitFetch workflow cost checker

[Get the competitor release brief and four more n8n workflows](n8n/agents/README.md)

[Review pull request costs](#what-will-this-pull-request-cost) · [Import five n8n budget gates](n8n/README.md)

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

## Estimate a task

For an initial estimate, try the task ID, quantity and USD budget. The Python function downloads the needed public rate catalogs and keeps the request local. You can supply an explicit `feed` with current models and tools to avoid any network request.

```python
from splitfetch import estimate_task_cost, check_workflow

example = estimate_task_cost("web_research", 1000, 20)
print(example)
if example["decision"] == "pass":
    # Review the plan and replace example counts before relying on it.
    print(check_workflow(example["plan"], refresh=True))
```

```sh
printf '%s' '{"task":"web_research","quantity":1000,"budget":20}' | splitfetch-check --estimate-task-cost
```

See [task IDs and units](https://www.splitfetch.com/api/task-templates). The web research scenario covers two searches and one snippet summary per question. Review `oneRetryUSD` and `plan`. Override `model`, `input` or `output` on text tasks. Set `retries` for whole-job retries. For an install-free alternative, import [costs-openapi.json](https://www.splitfetch.com/costs-openapi.json) and send the example to [estimate-task-cost](https://www.splitfetch.com/api/estimate-task-cost). Send only public IDs and numeric estimates.

## Find APIs for a job

[Try the seller planner](https://splitfetch.com/seller-planner) or use Python 1.2.0+. The planner matches a short public goal against a curated catalog, compares usage prices and shows which inputs each seller needs. The Python client downloads public prices and keeps your goal and steps on your machine.

```python
from splitfetch import discover_sellers, assemble_workflow

goal = "Check the forecast. If it rains, find local tent rentals."
offers = discover_sellers(goal)
for match in offers["matches"]:
    print(match["capability"], [c["seller"] for c in match["candidates"]])

estimate = assemble_workflow({"goal": goal, "jobs": 1000, "budgetUSD": "0.30"})
for path in estimate.get("scenarios", []):
    print(path["path"], path["maximumUSD"], path["decision"])
```

Use `discover_sellers({})` to list capability IDs. If a phrase is ambiguous, use explicit steps. Save this as seller-plan.json or use the [example](https://github.com/tolga-boop/splitfetch-action/blob/v1.2.0/examples/seller-plan.json).

```json
{"steps":[{"capability":"forecast"},{"capability":"local_search","when":"rain_forecast"}],"jobs":1000,"budgetUSD":"0.30"}
```

```sh
printf '%s' '{"goal":"Find local tent rentals"}' | splitfetch-check --discover-sellers
splitfetch-check --assemble-workflow seller-plan.json
```

The first path prices the forecast alone. The second adds one search per job. A single search can return multiple results. The full path determines the budget decision. Review funding minimums separately. Missing or stale prices can make a plan unknown. A plan without a budget is an unbudgeted preview. A discovery match or preview never authorizes spending.

Use 1–8 ordered steps. Set `calls`, `units` and `retries` for your workload, especially pages or image credits. Pin an offer with its exact `tool` ID. Only the last step may depend on a signal from the preceding step. Inspect the mappings, evaluate the condition in your application and recheck the selected scenario's `plan` before approval. The planner never calls a seller, tests the forecast or moves funds.

## What will this pull request cost?

Catch a model switch or extra retry before it ships. The [PR cost review](examples/cost-review.yml) compares the committed base and head plans using one set of prices. The result appears in the Actions job summary.

**Example · BLOCK** for a batch of 1,000 jobs

| USD per batch | Base | Proposed |
|---|---:|---:|
| Maximum | $48.00 | $127.00 |
| Budget | $50.00 | $50.00 |

The change adds $79.00 (+164.6%). Reduce the maximum by $77.00 to pass.

1. Commit a [cost plan](workflow.json) as `workflow.json` on the base branch. Set your counts, retry limits and budget. The action reads this file and cannot infer usage from arbitrary application code.
2. Copy [cost-review.yml](examples/cost-review.yml) into `.github/workflows/`. If you change the filename, update both the trigger and the input.
3. Change the plan in a pull request. A missing plan, unknown price or exceeded budget fails the job. To enforce it, make the check required and remove the paths filter so it runs on every PR.

The lower of the two budgets applies. Use a separately reviewed policy change for budget increases. Fixed unit prices come from the plan. For model or tool IDs the reviewer requests public rate feeds once per kind. Saved snapshots are rejected. The calculations run locally. No PR text or plan is sent to SplitFetch. Only the maximum includes retries. This checks estimates and cannot enforce provider spending.

<details><summary>Optional PR comment for same-repository branches</summary>

Grant `pull-requests: write` alongside `contents: read` and replace the final step with the snippet below. Keep the `pull_request` trigger. Use the built-in token and an Ubuntu runner with the GitHub CLI. Forks only receive the job summary.

```yaml
      - uses: tolga-boop/splitfetch-action/review@review-v1.0.0
        env:
          GH_TOKEN: ${{ github.token }}
        with:
          workflow: workflow.json
          comment: 'true'
```

One marked bot comment per PR is updated on subsequent runs. The step exposes `decision` and `deltaUSD`. The delta is empty when a comparison is unavailable.

</details>

## Check a budget in n8n

Import one of [five ready-to-run budget gates](n8n/README.md) for competitor monitoring, website research, local discovery, receptionist calls or multi-provider research. Each one checks a batch before downstream work. No key required.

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
      - uses: tolga-boop/splitfetch-action@v1.2.0
        id: estimate
        with:
          workflow: workflow.json
          refresh: 'false'
```

Block and unknown fail the step. Outputs include decision, normalUSD, maximumUSD, extraUSD, overUSD and affordableJobs (empty for zero cost). By default, the Action checks the supplied plan offline and prints only totals and the decision. Use a JSON file within the workspace up to 1 MiB. Protect the workflow and budget file with review if relying on them for CI.

To check a seller plan after checkout, save the example as seller-plan.json and use this step.

```yaml
- uses: tolga-boop/splitfetch-action@v1.2.0
  id: sellers
  with:
    mode: assemble
    workflow: seller-plan.json
    refresh: 'true'
```

`assemble` requires a budget and returns `decision`, `sellerTools` and `pathCosts` along with the cost outputs. `discover` accepts a goal or steps without budget fields, or an empty JSON object for the catalog. It returns `status` and `sellerTools`. Both seller modes require an explicit price refresh. CI prints only public tool IDs, statuses and cost fields. A discovery step cannot enforce a budget.

## Model and API pricing

Use [live.json](https://github.com/tolga-boop/splitfetch-action/blob/main/live.json) with `splitfetch-check live.json --refresh`, Python `check_workflow(plan, refresh=True)` or Action input `refresh: 'true'`. Refresh downloads the needed [model](https://splitfetch.com/api/model-rates) and [tool](https://splitfetch.com/api/tool-rates) catalogs from SplitFetch without sending your plan. Network errors or missing prices yield unknown. Offline checks trust your manual prices and saved snapshots. Snapshots expire after two hours.

Use 1–30 steps, 1–1,000,000 jobs and calls per job, and 0–100 retries at each level. Each step uses a USD amount per call, model ID with input and output text tokens per call, or tool ID with billing units per call. Use positive integer token and unit counts up to 1,000,000. Supply budgetUSD and unitUSD as nonnegative numbers or decimal strings with up to nine decimal places. Quote high-precision amounts. Missing retries default to zero in 1.1.0+. Review the adjustments in Python and CLI results. Set explicit retry limits for CI.

Estimates exclude taxes, extras and minimum purchases. Tool purchase minimums appear separately in Python and CLI results. No jobs are run or funds reserved.

## AI agent skill

Use this [workflow-cost-check skill](skills/workflow-cost-check/SKILL.md) with compatible agents to check budgets before bulk API and model calls.

```sh
npx skills add tolga-boop/splitfetch-action --skill workflow-cost-check
```

Connect the [read-only MCP server](https://splitfetch.com/agents#workflow) or use SplitFetch CLI 1.2+ from npm. Ask the agent to check the cost of 1,000 jobs under a $20 cap and compare allowed models with `optimize_workflow`. Model substitutions require review. Use npm 1.5+ for `discover-sellers` and `assemble-workflow`. The GitHub Action checks your explicit plan by default. Task estimates are separate scenarios.
