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

The [hosted notebook](notebooks/README.md) sets the IFM endpoint and model and reads `IFM_API_KEY`. The CLI uses the settings below. For `https://api.ifm.ai/v1`, the picker uses the low reasoning effort setting in `chat_template_kwargs`, a 4,096-token cap per request and up to three attempts per choice. It accepts only a complete JSON object with a single permitted action ID. Rejections are journaled without copying model text into progress messages. Resume with the same endpoint, model and implementation.

Before starting a campaign, set these three environment variables in the process that launches HelioLoop.

| Variable | Value |
|---|---|
| `LLM_API_URL` | OpenAI-compatible API base URL, e.g. `http://127.0.0.1:18236/v1`. A full `/chat/completions` URL is also accepted. Use HTTPS for a remote provider. The tandem runner retains its loopback requirement. |
| `LLM_API_KEY` | Bearer credential for that server. Supply it through your environment or secret manager. The journal omits authorization headers. |
| `LLM_MODEL_NAME` | Exact model ID or served alias that supports strict JSON Schema output. |

The runner starts with an authenticated chat-completion request with a single allowed answer, `ready`, before scheduling research actions. A missing setting, connection or authentication error, or invalid probe response fails startup. Live decisions use the same one-field enum, temperature 0 and seed 73. For the bundled server, pass `-StartLocalPlanner` to the PowerShell launcher and set the URL to `http://127.0.0.1:<port>/v1`. The launcher configures its alias and key from the same environment. Verification and standalone retrieval run without planner configuration.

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

A critic-recorded baseline miss sends the campaign to the debugging role and closes screening. The role offers the remaining checks as action IDs, one execution at a time. When the device run is missing or the picker is unavailable, code runs the first remaining check. Each `diagnostic` event records a boolean result and field comparisons or a machine-readable error code. Resume skips completed checks.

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

Set the DOI, absolute tolerances, efficiency target and action-picker settings. **Save settings** writes the protocol draft to `runs/.dashboard/next-protocol.json`. Planner settings last for the dashboard process. The API key is passed to the runner through its environment. **Save and start run** starts a new single-junction run against the configured endpoint. The runner locks a copy of the submitted protocol in its own journal before making any decisions. Use **View / refresh** to see new entries.

The DOI field controls the literature lookup for the bundled reference. The published deck, operating conditions and reference measurements stay tied to the frozen device. To model a different device, use a separately preregistered catalog.

## Use the tools and audit trail directly

From the activated environment, query any of the four retrieval routes. Keep standalone lookups in their own run directories. A public Semantic Scholar keyword query can receive HTTP 429. An authenticated `S2_API_KEY` can increase the available rate limit. The DOI lookup succeeded during implementation. arXiv's Atom endpoint timed out in the delivered run, and the agent retrieved four real results from arXiv's search site. Both attempts are preserved.

```powershell
python -m pvagent lookup --run-dir runs/paper semantic_scholar DOI:10.1039/D5DT02879E
python -m pvagent lookup --run-dir runs/arxiv arxiv "perovskite tandem current matching"
python -m pvagent lookup --run-dir runs/material nomad C10H53I30N17Pb5Sn5
python -m pvagent lookup --run-dir runs/web web "open SCAPS mixed tin lead perovskite device definitions"
```

Each `journal.sqlite3` contains an `events` table ordered by `n`. The literature, simulation, critic and debugging roles hand off through those entries. Requests, responses, role-specific choices, results and verdicts have individual entries. The response bytes live under `http/` and each simulation writes into a fresh `calls/` directory. The hash chain and per-file hashes support integrity checking against the recorded head. Results are committed one call at a time. After an interruption a completed result can be reused, while an unfinished call is visible and may be repeated in a new call directory.

**For a master's defense.** Use the archived run to demonstrate evidence retrieval, gate enforcement, and independent numerical replay. For a research comparison, preregister whole held-out devices, an error metric for each observable, and a fixed evaluation budget. Compare the agent's search decisions against a parameter sweep or physics-based search under that same budget. Report failed reproductions, engine disagreements and infeasible targets alongside successes. The present run establishes one working screening calculation and one ideal tandem reference. It supplies no estimate of predictive accuracy across a device population or of the benefit of the LLM over a simpler optimizer.


## Run a research mission from chat

Send a question and an absolute PCE target in **Chat Space**. Use the optional target field for an unambiguous numeric goal. The agent records its evidence checks, locks an eligible protocol, runs both solvers, and verifies the returned curves and artifacts. A DOI in the request pins the reference. The research thread reports evidence gaps and exhausted searches explicitly. The current automatic solver path covers one-sun single-junction PCE.

## Review an open question manually

Start `python dashboard.py` from the checkout with the locked environment. The legacy discovery-only workflow remains available through the CLI: `python -m pvagent discover --run-dir runs/question-1 --topic "How does series resistance affect the Saygili cell?"`. Discovery sends the question to public search services. Keep private information out of the query.

The literature role records the search requests, responses, failures and extracted values in a fresh journal. Discovery creates no campaign lock and executes neither simulator. Review the DOI, reported values, device inputs, resistance range and conditions. A missing or ambiguous device stays at `NEEDS_EVIDENCE`. A reviewer can attach a cited native project, bias convention, two-diode parameters, measured metrics and resistance variants to a retrieved DOI. This creates a new proposal and invalidates the old approval form.

Configure the planner, select one matched reference, set a PCE target above its published value and confirm explicitly. Only approve if the specified single-junction experiment actually addresses the question. The suggested target is the larger of 10% and the reference PCE plus 0.5 percentage points, rounded to two decimals. The reviewer may tighten the four benchmark tolerances. The journal binds approval to the exact proposal hash, implementation and immutable protocol. Every run and archive replay checks this sequence. An unsupported question needs more evidence or a new model before it can be answered.

The current solver adapters cover one-sun AM1.5G at 300 K with reviewed resistance variants or individually cited native designs. See [the design record format and deployment guide](MODAL.md). A DOI alone cannot establish a simulator input deck. An accepted reviewed run produces a verified ZIP under `runs/archives`. Retain the whole run directory, including the journal and matching implementation. Use `python -m pvagent verify --run-dir runs/question-1` for replay.
