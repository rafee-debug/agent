# Campaign report: Reproduce published detailed-balance results

**Computational candidate screening. Not experimentally validated. Not a scientific discovery claim.**

## Outcome

- Status: `MET`
- Benchmark met: every item was reproduced or retrieved within its fixed tolerance.
- Benchmark: 12 of 12 published cases reproduced within tolerance
- The loop stopped because the benchmark's stopping condition was satisfied, after 13 steps.

## What this does and does not show

- Every number below was produced by a tool call recorded in the ledger. None was written by the language model.
- Simulation results are predictions of a stated model under stated assumptions. No device was fabricated or measured.
- The verdict is arithmetic on those records against a target fixed in advance (`TARGET.lock.json`, sha256 `ae26ef1b317bd472...`).

## Run

- Objective: reproduction (Reproduce published detailed-balance results)
- Policy: scripted (gate G3)
- Engine: pvagent 0.1.0 / solcore 5.10.0; code commit 9fcf9c7160ac2ba679ac06b07390fb9cc67ca75b
- Gates passed when the run started: none
- Report written: 2026-12-06T08:15:24+00:00

## Benchmark checks

| item | result | detail |
|---|---|---|
| guillemoles2019_sq_1.10eV | pass | largest deviation: pce_percent -0.0975 (tolerance 0.15) |
| guillemoles2019_sq_1.12eV | pass | largest deviation: jsc_mA_cm2 -0.0892 (tolerance 0.15) |
| guillemoles2019_sq_1.42eV | pass | largest deviation: pce_percent -0.0505 (tolerance 0.15) |
| guillemoles2019_sq_1.55eV | pass | largest deviation: pce_percent -0.0696 (tolerance 0.15) |
| guillemoles2019_sq_1.62eV | pass | largest deviation: pce_percent -0.1041 (tolerance 0.15) |
| guillemoles2019_sq_1.77eV | pass | largest deviation: pce_percent -0.0720 (tolerance 0.15) |
| ruhle2016_sq_max_1.34eV | pass | largest deviation: pce_percent -0.0088 (tolerance 0.15) |
| futscher2016_si_sq_1.12eV | pass | largest deviation: pce_percent -0.0164 (tolerance 0.15) |
| futscher2016_2T_1.73eV | pass | largest deviation: pce_percent +0.0459 (tolerance 0.15) |
| futscher2016_2T_1.55eV_80pct | pass | largest deviation: pce_percent +0.0105 (tolerance 0.15) |
| futscher2016_4T_1.81eV | pass | largest deviation: pce_percent +0.0410 (tolerance 0.15) |
| futscher2016_4T_1.55eV | pass | largest deviation: pce_percent +0.0420 (tolerance 0.15) |

## Simulations

| id | mode | type | case / absorber | specification | PCE % | Voc V | Jsc mA/cm2 | FF % | plausible | counts | warnings |
|---|---|---|---|---|---|---|---|---|---|---|---|
| sim-0001 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.10eV | bandgap_eV=1.1, temperature_K=300.0, emission=front_only | 32.90 | 0.858 | 44.23 | 86.8 | yes | - | - |
| sim-0002 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.12eV | bandgap_eV=1.12, temperature_K=300.0, emission=front_only | 33.39 | 0.877 | 43.81 | 87.0 | yes | - | - |
| sim-0003 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.42eV | bandgap_eV=1.42, temperature_K=300.0, emission=front_only | 33.15 | 1.156 | 32.05 | 89.5 | yes | - | - |
| sim-0004 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.55eV | bandgap_eV=1.55, temperature_K=300.0, emission=front_only | 31.43 | 1.278 | 27.26 | 90.2 | yes | - | - |
| sim-0005 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.62eV | bandgap_eV=1.62, temperature_K=300.0, emission=front_only | 30.20 | 1.343 | 24.82 | 90.6 | yes | - | - |
| sim-0006 | reference_case | single_junction / detailed_balance | guillemoles2019_sq_1.77eV | bandgap_eV=1.77, temperature_K=300.0, emission=front_only | 27.73 | 1.484 | 20.47 | 91.3 | yes | - | - |
| sim-0007 | reference_case | single_junction / detailed_balance | ruhle2016_sq_max_1.34eV | bandgap_eV=1.34, temperature_K=298.15, emission=both_sides | 33.15 | 1.066 | 35.03 | 88.8 | yes | - | - |
| sim-0008 | reference_case | single_junction / detailed_balance | futscher2016_si_sq_1.12eV | bandgap_eV=1.12, temperature_K=298.15, emission=front_only | 33.48 | 0.878 | 43.81 | 87.1 | yes | - | - |
| sim-0009 | reference_case | tandem_2T / detailed_balance | futscher2016_2T_1.73eV | top_bandgap_eV=1.73, bottom_bandgap_eV=1.12, temperature_K=298.15, emission=front_only, top_absorptance=1.0 | 45.15 | 2.309 | 21.67 | 90.3 | yes | - | - |
| sim-0010 | reference_case | tandem_2T / detailed_balance | futscher2016_2T_1.55eV_80pct | top_bandgap_eV=1.55, bottom_bandgap_eV=1.12, temperature_K=298.15, emission=front_only, top_absorptance=0.8, top_emissivity=1.0 | 41.51 | 2.135 | 21.81 | 89.2 | yes | - | - |
| sim-0011 | reference_case | tandem_4T / detailed_balance | futscher2016_4T_1.81eV | top_bandgap_eV=1.81, bottom_bandgap_eV=1.12, temperature_K=298.15, emission=front_only, top_absorptance=1.0 | 45.34 | - | - | - | yes | - | - |
| sim-0012 | reference_case | tandem_4T / detailed_balance | futscher2016_4T_1.55eV | top_bandgap_eV=1.55, bottom_bandgap_eV=1.12, temperature_K=298.15, emission=front_only, top_absorptance=1.0 | 43.74 | - | - | - | yes | - | - |

## Evidence

| id | kind | query | sources answered | sources unavailable | items | first items |
|---|---|---|---|---|---|---|
| ev-0001 | literature | 10.1021/acsenergylett.6b00405 | semantic_scholar | - | 1 | 10.1021/acsenergylett.6b00405 |

## SCAPS-1D cross-validation

No cross-validation was prepared or ingested in this run.

## Decision log

Rationales are written by the policy. They are context for a reviewer, not evidence.

| step | tool | result | rationale (policy-written) | error |
|---|---|---|---|---|
| 1 | search_literature | ok | Locate the source of the tandem limits before reproducing them. | - |
| 2 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.10eV exactly as specified. | - |
| 3 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.12eV exactly as specified. | - |
| 4 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.42eV exactly as specified. | - |
| 5 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.55eV exactly as specified. | - |
| 6 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.62eV exactly as specified. | - |
| 7 | run_simulation | ok | Reproduce the published case guillemoles2019_sq_1.77eV exactly as specified. | - |
| 8 | run_simulation | ok | Reproduce the published case ruhle2016_sq_max_1.34eV exactly as specified. | - |
| 9 | run_simulation | ok | Reproduce the published case futscher2016_si_sq_1.12eV exactly as specified. | - |
| 10 | run_simulation | ok | Reproduce the published case futscher2016_2T_1.73eV exactly as specified. | - |
| 11 | run_simulation | ok | Reproduce the published case futscher2016_2T_1.55eV_80pct exactly as specified. | - |
| 12 | run_simulation | ok | Reproduce the published case futscher2016_4T_1.81eV exactly as specified. | - |
| 13 | run_simulation | ok | Reproduce the published case futscher2016_4T_1.55eV exactly as specified. | - |

## Reproducing this run

- Ledger: `ledger.jsonl` (hash-chained; `pvagent audit --run <this directory>` verifies it).
- `pvagent replay --run <this directory>` re-executes every simulation in the ledger and compares the numbers.
- Locked files: target `ae26ef1b317bd472380abbabb3d18417a89c84e45470000683f090c28ded770c`, published cases `096afe8a3aef400f5a121a89733407c55778f0e956ba4130bdbec862cc16e317`.
