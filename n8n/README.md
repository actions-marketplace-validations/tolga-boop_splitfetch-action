# Five n8n budget gates

Want a finished report? [Import the daily research workflows](agents/README.md), starting with the competitor release brief.

Open a JSON link below and save the file, or import its URL in n8n. Each template is inactive, uses built-in nodes and starts manually. No account or API key is needed for the cost check.

| Template | Sample workload | Cap |
|---|---|---:|
| [Competitor alerts](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/review-v1.0.0/n8n/competitor-monitor.json) | 30 news checks with a short summary | $1 |
| [Website research](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/review-v1.0.0/n8n/website-research.json) | 100 searches, page fetches and summaries | $3 |
| [Local business discovery](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/review-v1.0.0/n8n/local-business.json) | 100 Maps lookups with classification | $1 |
| [AI receptionist](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/review-v1.0.0/n8n/receptionist.json) | 250 four-minute calls with summaries | $40 |
| [Multi-provider research](https://raw.githubusercontent.com/tolga-boop/splitfetch-action/review-v1.0.0/n8n/research-budget.json) | 1,000 web and news searches with summaries | $2 |

Run the last example to see a budget block. In **Edit estimates**, lower the job count to 10 and run it again. The response includes the maximum estimated cost and the number of jobs the budget can cover. Prices can change.

## Use in a real workflow

1. Replace the example counts and rates with your own. The voice and page-fetch rates are illustrative. Edit the steps JSON to change public IDs, token limits or per-step retries. Whole-batch retries default to zero.
2. Connect your trigger before **Edit estimates** and run the gate once per batch. Preserve your original data in a separate node. The HTTP response contains the estimate.
3. Connect your own downstream workflow only to **Approved estimate**. Check that an intentionally small cap stops the run. Leave error handling set to stop. The gate itself makes no calls to paid providers, scrapes no websites and places no calls.

The only HTTP request sends the public model or tool IDs, counts, unit prices, retries and budget to [SplitFetch](https://splitfetch.com/agents). Keep prompts, credentials, phone numbers and customer records outside these fields. Pricing estimates exclude minimum purchases, taxes and unlisted fees.

Requests are anonymous by default. To link runs for usage reporting, you can optionally add `X-SplitFetch-Install-ID` with a randomly generated UUID v4 unique to your installation in the HTTP node. Never share it in a template. To disable usage counting add `X-SplitFetch-Usage: off`. Mark development traffic with `X-SplitFetch-Usage: test`.
