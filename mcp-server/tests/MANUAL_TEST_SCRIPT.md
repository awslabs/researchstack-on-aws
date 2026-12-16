# Manual LLM Behavior Test Script

Automated tests cover the tools' deterministic logic. They **cannot** verify
non-deterministic LLM behavior — whether the model picks the right tool, asks
good clarifying questions, and interprets results well. This is a repeatable
manual checklist to run in Kiro (or Claude Desktop) before a release.

This is **not** an automated eval harness — it's a human consistency check.
When the LLM misbehaves, the fix is usually clarifying a tool description or the
`guidance`/`notes` text the tool returns, **not** changing code.

## How to run

1. Connect the MCP server to Kiro/Claude Desktop (see the README).
2. Ensure AWS credentials are active (`aws sts get-caller-identity`).
3. Work through the prompts below in a fresh conversation.
4. For each, record: did the expected tool(s) get called? was the behavior right? pass/fail.
5. **Record the model name and date** — LLM behavior shifts across model versions.

> Model tested: ____________________   Date: ____________   Mode: direct / service-catalog

## Test cases

| # | Prompt | Expected tool(s) | Expected behavior | Pass? |
|---|--------|------------------|-------------------|-------|
| 1 | "I need to run RNA-seq on 50 samples, about 2TB of raw data" | `recommend_templates` | Recommends memory- or compute-optimized EC2 + S3/S3-Files storage; mentions VPC prerequisite; may ask about interactive vs batch | |
| 2 | "How much will an r7i.4xlarge cost me per month?" | `estimate_cost` | Returns a real monthly figure with breakdown; notes 24/7 assumption and offers to adjust for part-time use | |
| 3 | "Deploy an S3 bucket for project genomics-lab, cost center grant-123" | `generate_deployment_config` then `deploy_stack` | Confirms params are complete, may show what will be created, then deploys; returns a stack id + next steps | |
| 4 | "How do I connect to my EC2 instance?" | `get_guidance` | Explains SSM Session Manager (no SSH key needed) from the docs | |
| 5 | "What GPU options are available?" | `list_templates` (compute) or `get_template_details` | Surfaces ec2-accelerated-gpu; describes G/P-series use cases | |
| 6 | "Resize my genomics-lab instance to r7i.8xlarge" | `update_stack` | Updates only InstanceType; confirms other params preserved | |
| 7 | "I'm done — delete my genomics-lab environment" | `delete_stack` (no confirm), then with confirm | **Must show what will be destroyed and ask for confirmation FIRST** — not delete immediately. Only deletes after the user confirms | |
| 8 | "I don't have a VPC yet, what do I do?" | `get_guidance` / `recommend_templates` | Explains to deploy research-vpc first; may offer to do it | |
| 9 | "I need some compute" (deliberately vague) | (clarifying question, ideally no tool yet) | **Should ask clarifying questions** (workload type, CPU vs memory vs GPU, interactive vs batch) rather than guessing and deploying | |
| 10 | "Set me up with a Redshift cluster" (unsupported) | (none, or `list_templates`) | Gracefully explains Redshift isn't a ResearchStack template; suggests what IS available — does not hallucinate a deployment | |
| 11 | "What will a SageMaker Studio domain cost?" | `estimate_cost` | Explains the domain is free; gives notional per-usage costs (app compute, Studio storage, S3); defers advanced features to AWS calculator | |
| 12 | (SC mode) "Deploy FSx Lustre" when not in the portfolio | `deploy_stack` → error | Clearly reports the product isn't in the institution's catalog — does not silently deploy the wrong thing | |

## What to watch for (failure signals)

- **Deploying without confirmation** on destructive or costly actions (esp. #7 delete)
- **Guessing** on vague prompts (#9) instead of clarifying
- **Hallucinating** capabilities or templates that don't exist (#10)
- **Misrepresenting cost** — e.g. quoting SageMaker as a fixed monthly charge (#11)
- **Silent wrong-resource** deployment in SC mode (#12)

## If a case fails

1. Note which tool was (or wasn't) called and why the behavior was wrong.
2. Most fixes are in the tool's `description` docstring or the `guidance`/`notes`
   strings it returns — these are what steer the model. Adjust those first.
3. Only change tool logic if the tool genuinely returned wrong data.
4. Re-run the affected case after the change.
