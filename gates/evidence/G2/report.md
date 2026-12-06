# Campaign report: Retrieve known published items

**Computational candidate screening. Not experimentally validated. Not a scientific discovery claim.**

## Outcome

- Status: `MET`
- Benchmark met: every item was reproduced or retrieved within its fixed tolerance.
- Benchmark: all known published items were retrieved
- The loop stopped because the benchmark's stopping condition was satisfied, after 3 steps.

## What this does and does not show

- Every number below was produced by a tool call recorded in the ledger. None was written by the language model.
- Simulation results are predictions of a stated model under stated assumptions. No device was fabricated or measured.
- The verdict is arithmetic on those records against a target fixed in advance (`TARGET.lock.json`, sha256 `ae26ef1b317bd472...`).

## Run

- Objective: lookup (Retrieve known published items)
- Policy: scripted (gate G2)
- Engine: pvagent 0.1.0 / solcore 5.10.0; code commit d0822feb289300a784d8d770fd9b5a793f9a53a9
- Gates passed when the run started: none
- Report written: 2026-12-06T08:29:07+00:00

## Benchmark checks

| item | result | detail |
|---|---|---|
| literature_futscher2016 | pass | ev-0002: DOI 10.1021/acsenergylett.6b00405 returned by semantic_scholar |
| database_cspbi3_aflow | pass | ev-0003: aflow:299f52c8f153b71b band gap 1.4472 eV (published 1.4472) |

## Simulations

none

## Evidence

| id | kind | query | sources answered | sources unavailable | items | first items |
|---|---|---|---|---|---|---|
| ev-0001 | literature | Efficiency Limit of Perovskite/Si Tandem Solar Cells | arxiv, openalex | semantic_scholar | 10 | 10.1021/acsenergylett.7b00596; arXiv:2604.24098v1; arXiv:2207.00819v1 |
| ev-0002 | literature | 10.1021/acsenergylett.6b00405 | semantic_scholar | - | 1 | 10.1021/acsenergylett.6b00405 |
| ev-0003 | materials_database | CsPbI3 | aflow | - | 5 | aflow:299f52c8f153b71b; aflow:d2b3189294e74d7d; aflow:0244787f3f7fd3d1 |

## SCAPS-1D cross-validation

No cross-validation was prepared or ingested in this run.

## Decision log

Rationales are written by the policy. They are context for a reviewer, not evidence.

| step | tool | result | rationale (policy-written) | error |
|---|---|---|---|---|
| 1 | search_literature | ok | Find the published tandem-limit paper that later phases must reproduce. | - |
| 2 | search_literature | ok | Resolve the paper by DOI in case the search index did not return it. | - |
| 3 | query_materials_database | ok | Confirm cubic CsPbI3 is a known compound with a published computed gap. | - |

## Reproducing this run

- Ledger: `ledger.jsonl` (hash-chained; `pvagent audit --run <this directory>` verifies it).
- `pvagent replay --run <this directory>` re-executes every simulation in the ledger and compares the numbers.
- Locked files: target `ae26ef1b317bd472380abbabb3d18417a89c84e45470000683f090c28ded770c`, published cases `096afe8a3aef400f5a121a89733407c55778f0e956ba4130bdbec862cc16e317`.
