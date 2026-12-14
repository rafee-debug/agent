# Directing and defending a photovoltaic screening study

## Read the J–V curve before the score

The saved CSVs use terminal voltage in volts and **delivered** current density in mA/cm². At short circuit, V = 0 and J = Jsc. At open circuit, J = 0 and V = Voc. Between those intercepts the cell delivers power. The maximum-power point maximizes V × J. The analyzer interpolates each intercept and takes the maximum power on the sampled voltage grid.

At 1000 W/m², the incident power is 100 mW/cm². A density of 1 mA/cm² is 10 A/m². For this illumination, multiplying Vmpp in volts by Jmpp in mA/cm² gives output in mW/cm² and the same numerical value as efficiency in percent. Fill factor is 100 × Vmpp × Jmpp / (Voc × Jsc). It expresses how much of the Voc–Jsc rectangle the device can use. These unit shortcuts change with incident intensity.

**Check by hand.** Open the accepted Solcore curve. Multiplying 0.5750 V by 18.2641 mA/cm² gives 10.5019 mW/cm² within rounding. Divide that product by 0.696242 V × 23.1794 mA/cm² to obtain a fill factor of about 0.6507. Repeat with the native SCAPS export, whose `jtot` sign is positive into the device. The parser changes sign once. [Full-precision measurements](evidence/contact-study/result.json)

## Explain why series resistance changes fill factor

For positive delivered current density J, the internal junction voltage is Vj = Vterminal + JRs. The contact and sheet resistance dissipate J²Rs per unit area. At open circuit J = 0, so this voltage drop vanishes. At maximum power the current is appreciable. Reducing Rs moves the knee of the terminal J–V curve toward a higher voltage at a similar current. The shunt path and recombination parameters stay fixed in this counterfactual.

At the baseline maximum-power current of about 17.91 mA/cm², one Ω·cm² of resistance causes about 17.9 mV of voltage loss. The local sensitivity of maximum power to Rs is approximately −Jmpp². Near this operating point that is about −0.321 mW/cm² per Ω·cm². The agent uses this slope to propose resistance changes. The final decision uses a full recalculated curve because Jmpp also shifts.

**Check the mechanism.** Across the two SCAPS cases the modeled FF rises from 59.4008% to 65.1798%. Compare the much smaller change in Voc, then inspect the slightly higher Jsc. A nonzero slope in the internal illuminated characteristic allows terminal Rs to affect Jsc as well. A claim that series resistance improves the absorber band gap would require entirely different evidence.

## Know which physics each engine represents

Solcore evaluates an effective circuit with two exponential recombination currents, a parallel shunt and an effective photocurrent. Its input `jsc` denotes the circuit photocurrent source, in A/m². The operating-point Jsc is measured from the solved terminal curve. The two saturation currents, ideality factors and shunt can compensate for one another in an illuminated fit. A good J–V residual alone cannot identify trap densities, defect species, or carrier mobilities.

SCAPS solves a spatially resolved one-dimensional semiconductor model with electrostatics and carrier transport. Its layer thicknesses, band offsets, doping, recombination and interface settings come from the source deck. The program requires a spectrum and transport assumptions even when the terminal metric of interest is only efficiency. The runnable adapter records a fresh deck, script and native output for each design. A SCAPS exit code of 6 occurred on normal scripted exit in the tested installation. The adapter also requires a fresh, completed curve, matching conditions and physically meaningful intercepts. [SCAPS manual](https://scaps.elis.ugent.be/SCAPS%20manual%20most%20recent.pdf) · [Solcore documentation](https://docs.solcore.solar/en/latest/Solvers/solving_solar_cells.html)

**Defend the cross-check.** Name the shared evidence before interpreting agreement. SCAPS generated the authors’ baseline used to fit Solcore, so these are two computational representations of one published device. The agreement supports the restricted terminal-resistance study. Transfer to another device requires evidence about its own recombination, optical generation and contact behavior.

## Work through the tandem calculation

A two-terminal stack forces the same current through both subcells. At a given current, the two junction voltages add. The top junction removes high-energy photons, so the bottom junction must see the transmitted spectrum. Giving both unfiltered one-sun spectra would count some incident photons twice.

The bundled calculation uses ideal step absorption, one emitting hemisphere per junction, radiative saturation currents, full collection, an ideal interconnect and no luminescent coupling. It supplies the resulting photocurrents to Solcore's series-connected junction solver. Read the two generated photocurrents and the terminal Jsc in the JSON. The lower photocurrent limits short-circuit delivery in this ideal case. Real tandems require transport, parasitic absorption, nonradiative losses and a defensible interconnection model. A full drift-diffusion tandem screening campaign would also need a validated tandem SCAPS deck or matched filtered subcell simulations. [Reference output](evidence/tandem-reference/result.json) · [Neder et al.](https://doi.org/10.1117/1.JPE.12.015502)

```powershell
python -m pvagent reference-tandem --run-dir runs/tandem-check
python -m pvagent verify --run-dir runs/tandem-check
```

## Configure the action picker

Before starting a campaign, set these three environment variables in the process that launches HelioLoop.

| Variable | Value |
|---|---|
| `LLM_API_URL` | OpenAI-compatible API base URL, e.g. `http://127.0.0.1:18236/v1`. A full `/chat/completions` URL is also accepted. Use HTTPS for a remote provider. The tandem runner retains its loopback requirement. |
| `LLM_API_KEY` | Bearer credential for that server. Supply it through your environment or secret manager. The journal omits authorization headers. |
| `LLM_MODEL_NAME` | Exact model ID or served alias that supports strict JSON Schema output. |

The runner sends one authenticated chat-completion request with a single allowed answer, `ready`, before scheduling research actions. A missing setting, connection or authentication error, or invalid probe response fails startup. Live decisions use the same one-field enum, temperature 0 and seed 73. For the bundled server, pass `-StartLocalPlanner` to the PowerShell launcher and set the URL to `http://127.0.0.1:<port>/v1`. The launcher configures its alias and key from the same environment. Verification and standalone retrieval run without planner configuration.

## Direct a prospective study

For single-junction candidates, copy `example-study.json` into a new study directory with its model files. It illustrates the same published family with an alternative resistance of 1.54 Ω·cm². The included catalog is an interface example with known provenance. A new study can compare multiple physically parameterized compositions and resistance choices.

1. Define the question, exact operating conditions, efficiency target, reference DOI, and published Voc, Jsc, FF and PCE. Select a known reference that exercises the device physics relevant to the candidate. The released catalog adapter covers one-sun AM1.5G, 300 K, and the documented four-metric agreement tolerances.
2. Give each design a unique ID, composition, reduced integer Hill formula, series resistance in Ω·cm², a SCAPS 3.3.12 settings file and its SHA-256. Keep the model files under the catalog directory. Enable terminal Rs in each deck. Use the stock AM1_5G 1 sun spectrum and the delivered reference's terminal sign convention. Supply decks whose active optical inputs are available in the installation. Prefer self-contained absorption models for portability.
3. Supply `two_diode_SI` with n1 and n2 dimensionless, j01 and j02 in A/m², jsc as effective one-sun photocurrent in A/m², and R_shunt in Ω·m². Record how those quantities were obtained and why they apply. A composition or database band gap alone cannot determine these parameters. Independently obtained optical and electrical inputs strengthen a prospective assessment.
4. Freeze the catalog and its referenced deck hashes before launching. For a thesis, put that revision in dated version control or an independently timestamped repository. The built-in hash check detects changes against the supplied digest. It does not supply external proof of the registration date.
5. For a deck other than the byte-locked Saygili reference, provide a native project JSON under the study directory. Set `device_project`, `device_project_sha256` and `device_bias_sign` (+1 for a right-biased positive terminal, −1 for left). Specify the one-sun AM1.5G illumination and temperature in that project. The adapter changes the series resistance for each case.
6. Run the known reference and candidate search through the same entry point. The planner receives candidate simulation calls only after the reference passes both solvers and a materials lookup succeeds for the candidate formula. Only same-design, same-condition results can satisfy the critic.

```powershell
$studyHash = (Get-FileHash .\example-study.json -Algorithm SHA256).Hash
.\Run-Study.ps1 -Study .\example-study.json -StudyHash $studyHash -RunDirectory .\runs\catalog
```

The run archives the catalog and decks in its `inputs` directory. The two model families must describe the same design. The software checks identifiers, hashes, temperature, spectrum, power, numerical ranges and output agreement. The operator is responsible for physically matching the parameterizations, judging the representative baseline, and checking model-form uncertainty. An arbitrary deck paired with unrelated fit parameters can be scientifically meaningless despite plausible units.

In a single-junction report, `reproduction` lists Solcore and `helioloop_device` separately. A `missing` engine has no completed baseline result. A `missed` engine has a result outside tolerance. Its failed metrics include the observed and published values, absolute error, error as a percentage of the published value, and excess over the locked tolerance in native units and as a percentage of that tolerance. FF and PCE differences use percentage points.

### Automatic baseline diagnostics

A completed miss closes screening. The agent offers only the next untried check. The picker can return an action ID only. A missing device run or picker error leaves a single mandatory action. Each `diagnostic` journal event records a boolean result and field comparisons or a machine-readable error code. Resume skips completed checks.

1. `deck_parameters` compares the locked definition with the parsed fields and projected layers, traps, contacts and interfaces.
2. `units_and_exponents` checks unit labels, converts simulator values back to SI and records the signed base-ten logarithm of each nonzero magnitude ratio.
3. `interface_recombination` checks the scope of the validated controls and evaluates sheet currents against native short-circuit samples.
4. `optical_generation` checks the illumination, active absorption laws, depth profile, integrated photon losses and independent generation samples.

These probes cover the [locked Saygili reconstruction](device_simulator/VALIDATION.md#saygili-baseline-diagnostics). A native catalog project or a different deck receives `not_published_projection`. The probes never edit code, fit parameters or change the protocol. If a previously failing projection passes the same check when rebuilt by the current implementation, `restart_baseline` retires all previous simulations from the active results. Their evidence stays in the journal. Solcore and the device simulator must produce fresh baseline curves and pass the critic before screening resumes.

An unresolved miss after four actions returns `REPRODUCTION_FAILED` with the original metric report and `human_review_required`. A failed solver call remains retryable as `BLOCKED`. After changing code, use a fresh run directory as required by the manifest lock. The previous journal remains independently verifiable.

### Archive an accepted single-junction campaign

From the repository root, run the following command in the project environment.

```powershell
python -m pvagent archive --run-dir runs/my-study
```

The default output is `runs/my-study.zip`. Use `--output exports/my-study.zip` to choose a different, unused file outside the run directory. The command copies the journal, result and journaled files into a temporary directory. It replays the recorded implementation and requires a final `TARGET_MET` with a critic-accepted design. It reads the saved study or next-run settings when present. No planner, network access or new simulations are needed.

Use the checkout that ran the campaign. To re-export the [14 December screening](evidence/saygili-screening-20261214/), use a Git checkout with the original implementation at `d41d00c` in its history. Once the ZIP is built, neither verification command needs Git.

Extract the ZIP into an empty directory. From that directory, run the first check with the Python 3.12 standard library and the second in the project environment.

```powershell
python -I -S verify_export.py
python -B -m pvagent verify --run-dir evidence
```

Compare the journal head with the one recorded at export. Save the printed ZIP SHA-256 separately when sharing the package. The offline check verifies file hashes and the journal chain, compares the SQLite and JSONL records, recomputes the operating points from the raw curves and checks the two-engine decision. The second command replays the packaged critic. The `evidence/` directory contains the original solver outputs and response bodies, derived CSV tables and PNG/SVG figures. Call numbers refer to journal events. Optical profiles appear when the recorded projects supply them.

## Local dashboard

From the checkout, use the same Python 3.12 environment as the campaign.

```powershell
python dashboard.py
```

Open [the local dashboard](http://127.0.0.1:8765). Use the run selector to view saved verdicts, engine labels, diagnostics, accepted designs and the last journal entry. It reads `evidence/` and `runs/` and links to the research write-up.

### Start with a question

1. Enter a question such as “How does series resistance affect mixed tin–lead perovskite cells?” and select **Find references**. Discovery sends the question to public search services. The Research Lead records literature, web, dataset, citation and material searches with raw HTTP responses. Failed requests stay visible. The run stops at review, before any target lock or simulation.
2. Inspect the DOI links, source events, Voc, Jsc, fill factor and efficiency. Explicit labels and units are required for extraction from abstracts. Conflicting values remain unresolved. A composition match alone cannot identify a device. A paper without matching solver inputs appears under **References needing more evidence**.
3. Select a reference and review the efficiency target and absolute tolerances. You can tighten the limits. Tick the confirmation box and select **Lock protocol and start campaign**. The confirmation binds the selected source and settings to the hash of the reviewed proposal. An old or already submitted form cannot start a different campaign.
4. The Director schedules both baseline checks, diagnostics when required, then screening if reproduction passes. A qualifying Solcore prediction requires an independent same-design device check. Only a critic-accepted campaign produces a **Download verified evidence ZIP** link. A failed reproduction, blocked run or exhausted search retains the journal and decision for inspection.

The dashboard uses the configured action picker for a reviewed campaign. With all three planner settings empty, reviewed topics use a fixed priority order over the same admissible menus. The original direct run and lookup commands remain available. Discovery alone can also be started with `python -m pvagent discover --run-dir runs/question --topic "your question"`. Open that run in the dashboard to review it.

### Published device inputs

The bundled reference uses its pinned deck and J–V export. For a different reference, the Research Lead can match an indexed DOI to a Zenodo dataset with a related publication identifier and a `pv-device.json` file. It also indexes `studies/*/pv-device.json` locally. Each record uses `format` set to `pv-device-v1`, `reference_doi`, `title`, `composition`, `hill_formula`, `spectrum` set to `AM1.5G`, `incident_W_m2` set to 1000, the simulator's exported `project` object at 300 K, `device_bias_sign` of +1 or −1, `two_diode_SI` with `n1`, `n2`, `jsc`, `R_shunt`, `j01`, `j02`, and an array of candidate `series_resistances_ohm_cm2`. The optional `published` object uses `voc_V`, `jsc_mA_cm2`, `ff_pct` and `pce_pct`. The solver inputs must describe the same experimental or simulated reference.

Alternatively, use **Add published inputs for a reference** to supply cited model inputs during review. Enter the four published values from one table if extraction was incomplete. The system checks the input structure and one-sun power identity and offers an updated proposal. This step leaves the target unlocked. Never substitute the bundled model for an unrelated paper. When an appropriate model is unavailable the run stays at `NEEDS_EVIDENCE`. Deck-specific diagnostics report `not_published_projection` for other native projects and do not trigger a retry.

### Campaign files

The SQLite journal tracks `topic`, source calls and results, `protocol_proposal`, `human_confirmation`, `next_protocol_lock`, role requests and replies. `result.json` mirrors the terminal `run_status`. The last accepted event hands off to the Archivist. The ZIP appears at `runs/archives/<run-name>.zip` with the export receipt in `<run-dir>/archive.json`. The receipt is written after the evidence is sealed so it cannot change the journal head. Use the [two replay checks](#archive-an-accepted-single-junction-campaign) on the extracted files.

### Direct runs against the bundled device

Set the DOI, absolute tolerances, efficiency target and action-picker settings. **Save settings** writes the protocol draft to `runs/.dashboard/next-protocol.json`. Planner settings last for the dashboard process. The API key is passed to the runner through its environment. **Save and start run** starts a new single-junction run against the configured endpoint. The runner locks a copy of the submitted protocol in its own journal before making any decisions. Use **View / refresh** to see new entries.

The DOI field controls the literature lookup for the bundled reference. The published deck, operating conditions and reference measurements stay tied to the frozen device. To model a different device, use the review flow or a separately preregistered catalog.

## Use the tools and audit trail directly

From the activated environment, query any of the four retrieval routes. Keep standalone lookups in their own run directories. A public Semantic Scholar keyword query can receive HTTP 429. An authenticated `S2_API_KEY` can increase the available rate limit. The DOI lookup succeeded during implementation. arXiv's Atom endpoint timed out in the delivered run, and the agent retrieved four real results from arXiv's search site. Both attempts are preserved.

```powershell
python -m pvagent lookup --run-dir runs/paper semantic_scholar DOI:10.1039/D5DT02879E
python -m pvagent lookup --run-dir runs/arxiv arxiv "perovskite tandem current matching"
python -m pvagent lookup --run-dir runs/material nomad C10H53I30N17Pb5Sn5
python -m pvagent lookup --run-dir runs/web web "open SCAPS mixed tin lead perovskite device definitions"
```

Each `journal.sqlite3` contains an `events` table ordered by `n`. Requests, responses, decisions and results have individual entries. The response bytes live under `http/` and each simulation writes into a fresh `calls/` directory. The hash chain and per-file hashes support integrity checking against the recorded head. Results are committed one call at a time. After an interruption a completed result can be reused, while an unfinished call is visible and may be repeated in a new call directory.

**For a master's defense.** Use the archived run to demonstrate evidence retrieval, gate enforcement, and independent numerical replay. For a research comparison, preregister whole held-out devices, an error metric for each observable, and a fixed evaluation budget. Compare the agent's search decisions against a parameter sweep or physics-based search under that same budget. Report failed reproductions, engine disagreements and infeasible targets alongside successes. The present run establishes one working screening calculation and one ideal tandem reference. It supplies no estimate of predictive accuracy across a device population or of the benefit of the LLM over a simpler optimizer.

