# HelioLoop

## HelioLoop Device Simulator

Design a multilayer cell, run a one-dimensional drift–diffusion simulation and inspect its electrical and optical response in a desktop application or from Python. The simulator has its own installation, example projects, reference measurements and native build workflow. [Install and run the simulator](device_simulator/README.md) · [Numerical validation](device_simulator/VALIDATION.md) · [Capability matrix](device_simulator/PARITY.md)

HelioLoop coordinates six roles for computational photovoltaic device screening. Start with a [question in the dashboard](OPERATOR.md#start-with-a-question) or a locked study. Its first study asked whether lowering terminal series resistance in a published mixed Sn–Pb perovskite device could raise simulated efficiency from 9.3709% to at least 10.00% under AM1.5G illumination at 300 K. The original run reached **10.5018% in Solcore and 10.5118% in SCAPS-1D** at 0.20 Ω·cm².

[Research results and J–V curves](RESULTS.md) · [Physics and operator guide](OPERATOR.md) · [Frozen benchmark](protocol/benchmark.json) · [Machine-readable result](evidence/contact-study/result.json)

## Two-terminal perovskite/silicon extension

**Reproduction failed.** The archived tandem reports 32.70% efficiency. The reconstruction gave 7.25% in Solcore and 7.99% in SCAPS-1D. Both engines put the top cell near 4.72 mA/cm² against 21.57 mA/cm² in the reference. The critic kept the screening gate closed. [Verified run and numeric checks](evidence/two-terminal/result.json)

The tandem study reconstructs the published CsSnBr₃/silicon device with a 250 nm top absorber and 130 µm silicon base. One local planner selects research and simulation tools. A transfer-matrix calculation supplies both cells’ optical generation. Solcore and native SCAPS-1D each calculate the two subcell J–V curves, which the agent joins at common current. The critic checks the held-out curves, each engine’s efficiency and agreement, and a maximum top-to-bottom current mismatch of 0.50 mA/cm². Screening a different absorber thickness requires a successful reference reproduction.

Run `.\Run-Study.ps1 -Tandem -RunDirectory .\runs\two-terminal` from PowerShell. The tandem guide describes the original source files, the mislabeled top deck, the reconstructed optical inputs, and the distinction between the archived 32.70% device and the later 29.76% journal case. [Tandem results, methods and reproduction commands](TANDEM.md) · [Locked tandem benchmark](protocol/tandem-v1.json) · [Source dataset](https://doi.org/10.17632/v8jhf7r6tf.1)

The separate January **v1b** attempt uses the active CsSnBr₃ material absorption model at the same published geometry. Its report gives the Solcore and native SCAPS results and accounts for the remaining loss against the available above-gap photons. [v1b report and replay commands](tandem-reference-v1b/README.md)

## What the benchmark shows

| Simulated device | Series resistance (Ω·cm²) | Solcore efficiency | SCAPS-1D efficiency |
|---|---:|---:|---:|
| Reproduction of the 9.3709% published baseline | 3.67 | 9.3659% | 9.3747% |
| Agent-selected design | 0.20 | 10.5018% | 10.5118% |

The gain came mainly from fill factor, which rose from about 59.4% to 65.1% in Solcore. Open-circuit voltage stayed near 0.696 V in both models. At open circuit the current is zero. Near maximum power, lowering series resistance reduces the voltage lost at the terminals. The agreement supports this computational contact-loss study. The Solcore calibration used the authors’ simulated J–V curve, and experimental performance at the selected resistance remains unverified. [Published device and source data](https://github.com/ODTUGUNAM/Mixed-SnPb-Perovskite-Simulation)

![Current density and delivered power versus voltage for the published baseline and reduced-resistance device in both solvers](evidence/contact-study/jv-comparison.png)

## Run the demonstration

New single-junction runs use Solcore and the bundled Python device simulator. They require Python 3.12, an action-picker endpoint and HTTPS access for retrieval. The Windows launcher can start the bundled planner. With the locked dependencies installed, other hosts can run `python -m pvagent run --run-dir runs/first` from the checkout. The legacy tandem runner still requires SCAPS-1D. [Active single-junction protocol](protocol/benchmark-device-v1.json) · [Planner configuration](OPERATOR.md#configure-the-action-picker)

```powershell
git clone https://github.com/rafee-debug/agent.git
cd agent
$env:LLM_API_URL = "http://127.0.0.1:18236/v1"
$env:LLM_API_KEY = [guid]::NewGuid().ToString("N")
$env:LLM_MODEL_NAME = "pv-planner"
.\Run-Study.ps1 -StartLocalPlanner -RunDirectory .\runs\first
```

The example creates a session key for the bundled llama.cpp server. The launcher installs pinned Python packages, verifies the server and weights by SHA-256, starts the model on the configured loopback port, and verifies the run before exiting. The bundled planner is llama.cpp b12644 with Qwen2.5-0.5B-Instruct Q4_K_M, a model download of approximately 491 MB. Use `-RuntimeDirectory` for a persistent cache and `-Python` to locate Python 3.12. For an existing compatible server, set the three variables to its URL, key and model ID and omit `-StartLocalPlanner`. [Planner configuration](OPERATOR.md#configure-the-action-picker) · [Model](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF) · [Inference engine](https://github.com/ggml-org/llama.cpp/releases/tag/b12644)

To check the delivered result, use the verifier. With the Python dependencies installed, verification runs offline and requires neither a model server nor SCAPS. The verifier rehashes the evidence, reparses native SCAPS exports, calculates operating points from saved curves, and replays every candidate decision.

```powershell
.\Run-Study.ps1 -VerifyOnly -RunDirectory .\evidence\contact-study
```

A repeated invocation with the same run directory resumes from completed tool calls. Use a fresh directory for a new search or a changed implementation. Live sources can change, and a fresh model call can choose a different admissible action. Offline replay verifies whether the archived evidence supports the archived decision.

## Run the tests and replay the evidence

From the repository root, these commands create a Python 3.12 environment, run the regression tests, and audit the archived studies. After dependency installation, these checks run offline. The tests exercise unit conversion, current matching, series coupling, target locking, missing evidence, numerical disagreement, and artifact integrity.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m pvagent verify --run-dir evidence/contact-study
.\.venv\Scripts\python.exe -m pvagent verify --run-dir evidence/catalog-example
.\.venv\Scripts\python.exe -m pvagent verify --run-dir evidence/tandem-reference
```

The two contact studies should replay as `TARGET_MET`. The tandem calculation should replay as `REFERENCE_ONLY`. It returned 45.0600% for an ideal series-connected pair with 1.73 eV and 1.12 eV band gaps, compared with a published radiative limit of 45.1%. [Tandem result](evidence/tandem-reference/result.json) · [Published comparison](https://www.lmpv.nl/wp-content/uploads/2021/02/Chapter7.pdf)

## How the team works

The single-junction [dispatcher](pvagent/team.py) schedules one component at a time. Each reads committed SQLite events, receives its own copy of the locked settings and records structured results. The [Director](pvagent/director.py) assigns actions from fixed menus. The [Research Lead](pvagent/research.py) retrieves sources and assembles a proposal for human review. The [Simulation Lead](pvagent/simulation.py) runs the solvers. The [Critic](pvagent/judge.py) applies the [numerical gates](pvagent/critic.py). The [Diagnostics checker](pvagent/checker.py) executes one admissible probe at a time. On acceptance the [Archivist](pvagent/archivist.py) calls the existing export and independent verification path.

The picker can return only an offered identifier. Search queries are formatted by code. Source text, planner responses and solver logs remain evidence. No model can issue a verdict, approve a proposal or rewrite the protocol. The separate two-terminal runner keeps its existing workflow.

| Capability | Implementation and evidence |
|---|---|
| Published work | arXiv Atom search with a fallback to arXiv's search site. Semantic Scholar supports keyword search and direct DOI retrieval. Each successful response carries source identifiers. Optional `S2_API_KEY` authenticates shared-rate-limit requests. |
| Materials properties | NOMAD entries API queries the reduced Hill formula and saves matching entry IDs, available band gaps, and reported device metrics. A successful composition query is mandatory before that composition can be simulated. An API error leaves this prerequisite unmet. |
| General web search | Exa's hosted MCP web-search tool retrieves sources outside the specialist indexes. Raw responses and normalized source links are archived. |
| Primary simulation | Solcore's `solar_cell_solver` executes a calibrated two-diode junction, including the specified terminal resistance. The run saves the computed J–V curve, calibration parameters, and numerical figures of merit. |
| Independent solver | The single-junction agent calls the Python device simulator through its project bridge, archives the native terminal sweep and converts it to delivered current for the critic. |
| Critic and persistence | Both simulators must match four published baseline metrics. Each screening J–V curve receives a numerical verdict. A qualifying Solcore design is held for a device-simulator cross-check. Acceptance requires both efficiency thresholds and all four agreement tolerances at the same design point. SQLite transactions, a per-run lock and hashed raw files support interruption and replay. |

Read the [Solcore solver documentation](https://docs.solcore.solar/en/latest/Solvers/solving_solar_cells.html), [pyscaps API examples](https://pypi.org/project/pyscaps/), [NOMAD API](https://nomad-lab.eu/prod/v1/api/v1/extensions/docs), [arXiv API](https://info.arxiv.org/help/api/index.html), [Semantic Scholar API](https://www.semanticscholar.org/product/api) and [Exa MCP implementation](https://github.com/exa-labs/exa-mcp-server).

`TARGET_MET` is the only successful campaign status. A baseline miss suspends screening and starts [four ordered checks](OPERATOR.md#automatic-baseline-diagnostics). A corrected projection requires fresh baselines. An unresolved miss produces `REPRODUCTION_FAILED` for human review. An unavailable required tool can produce `BLOCKED`, which is retryable. A finished search space with no qualifying design produces `SEARCH_EXHAUSTED`. The default resolution is 0.01 Ω·cm² across a finite interval. These outcomes preserve the numerical target.

## Architecture precedents

| Research system | Mechanism adopted here |
|---|---|
| **PeroMAS** | The authors bring published evidence, domain tools, simulation and analysis into a perovskite research loop. HelioLoop gives one planner access to those computational functions and stores returned evidence between decisions. [Wang et al., KDD 2026](https://doi.org/10.1145/3770855.3818858) |
| **OSCAgent** | A planner, generator and experimenter retrieve earlier candidates and feed evaluations into later proposals in organic photovoltaics. HelioLoop's resistance proposals use the latest simulated maximum-power current and efficiency shortfall. [Hu et al., arXiv](https://arxiv.org/abs/2602.04510) |
| **TeLLAgent** | A supervisor and executor handle planning and structured tool invocation in a system demonstrated on organic materials. Here one model chooses an action identifier. Code resolves the arguments, checks admissibility and executes the solver. [Sun et al., Chemical Science 2026](https://doi.org/10.1039/D5SC09883A) |
| **Guo et al.** | The authors coupled four agents with evidence on absorbers, transport materials and interfaces, then characterized the devices experimentally. HelioLoop keeps absorber identity, interface assumptions and the tested terminal-loss change explicit. Stability or durability would require their own evidence. [Science 2026](https://doi.org/10.1126/science.aef1620) |

## Additional studies

The package includes a published ideal two-terminal perovskite/silicon reference and a catalog interface for independently parameterized single-junction studies. The operator guide gives the inputs, commands, units and applicability limits. Each prospective catalog has its own immutable study identity, known-device reproduction and same-design device-simulator check. [Operator guide](OPERATOR.md)

| To inspect or change | Start here |
|---|---|
| How the planner chooses a tool | [Admissible menus](pvagent/agent.py) · [Journal routing](pvagent/mailbox.py) |
| How the scientific pass/fail decision is calculated | [Deterministic critic](pvagent/critic.py) · [Frozen protocol](protocol/benchmark.json) |
| Current signs, units, simulation parameters and SCAPS parsing | [Device models](pvagent/physics.py) |
| Tool calls and solver outputs from the demonstration | [SQLite action journal](evidence/contact-study/journal.sqlite3) · [Per-call artifacts](evidence/contact-study/calls/) |
| Inputs for a prospective screening study | [Example study catalog](example-study.json) · [Operator guide](OPERATOR.md) |

## License and attribution

The repository carries the [Apache License 2.0](LICENSE). The authors’ reference model and spreadsheet carry their original [MIT license](reference/LICENSE.txt). Cite Saygili et al. when using those device inputs or comparing against their simulations. [Paper](https://doi.org/10.1039/D5DT02879E) · [Authors’ pinned source](https://github.com/ODTUGUNAM/Mixed-SnPb-Perovskite-Simulation/tree/a718f4e801793d708e07a7515ab4d6f5e4de8b32)
