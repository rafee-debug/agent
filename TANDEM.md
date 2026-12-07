# Two-terminal CsSnBr₃/silicon reproduction

**Computational candidate screening.** This study asks whether two electrical models supplied with the same optical generation can reproduce a published simulated tandem. Its validation case is the January 2026 version 1 archive by Ezequiel Paz Totolhua and colleagues. The frozen case uses 250 nm CsSnBr₃ on a 130 µm silicon base. The archive supplies stage-4 standalone J–V curves, stage-6 matched subcell curves, and a stage-7 tandem curve with numerical points. [Reference dataset and download](https://doi.org/10.17632/v8jhf7r6tf.1)

## Which number is being reproduced?

The delivered campaign finished with **REPRODUCTION_FAILED** after 14 successful tool calls. Both engines saw a top cell that supplied about one fifth of the required current. The optical calculation predicted 4.716 mA/cm² of above-gap top-cell generation even with unit collection. This locates a substantial part of the discrepancy upstream of electrical transport. Because both engines share this optical input, their agreement on low top-cell current cannot verify the optical reconstruction independently.

| Stage-6 or stage-7 quantity | Archived reference | Solcore | SCAPS-1D |
|---|---:|---:|---:|
| Top Jsc (mA/cm²) | 21.568 | 4.716 | 4.716 |
| Bottom Jsc (mA/cm²) | 21.569 | 23.313 | 23.282 |
| Absolute subcell mismatch (mA/cm²) | 0.001 | 18.597 | 18.566 |
| Tandem Voc (V) | 1.773 | 1.769 | 1.864 |
| Tandem Jsc (mA/cm²) | 21.567 | 4.716 | 4.716 |
| Tandem FF (%) | 85.52 | 86.88 | 90.91 |
| Tandem PCE (%) | 32.70 | 7.25 | 7.99 |

The simulated curves do not cover the full current range of the held-out J–V test. The journal records this as a failed coverage check. No screening target was locked and zero new thicknesses were screened. [Full numeric verdict](evidence/two-terminal/result.json) · [Reproducible journal and solver exports](evidence/two-terminal/)

![Published and simulated tandem J–V curves beside the subcell short-circuit currents](evidence/two-terminal/tandem-comparison.png)

| Source | Top absorber | Silicon base | Tandem Jsc | Voc | FF | PCE |
|---|---:|---:|---:|---:|---:|---:|
| Mendeley v1, stages 6 and 7 | 250 nm | 130 µm | 21.567 mA/cm² | 1.773 V | 85.52% | 32.70% |
| April 2026 article, TiO₂ case | 200 nm | 278 µm | 19.02 mA/cm² | 1.83 V | 85.30% | 29.76% |

The v1 fill factor comes from the archived maximum sampled power divided by Voc × Jsc. The later journal article describes a different optimized stack and includes its tandem J–V in Figure 16. Combining its metrics with the January data would compare two devices. [Published paper](https://doi.org/10.3390/pr14091415) · [January archive](https://doi.org/10.17632/v8jhf7r6tf.1)

The archive supplies all seven native layer material files and absorption tables for the five distinct materials. Both supplied device-definition files contain silicon emitter/base/BSF layers, including the one named `Perovskite Top subcell.def`. The archive also lacks wavelength-dependent real refractive indices for the top films and a fully specified optical interconnect. These gaps prevent confirmation of the authors’ exact top-device inputs. The reference inputs bundled here are unchanged, with original filenames and hashes. Paz Totolhua et al. distribute them under CC BY 4.0. Generated SCAPS decks and optical profiles are HelioLoop reconstructions. The downloaded RAR SHA-256 is recorded in the protocol. [Dataset](https://data.mendeley.com/datasets/v8jhf7r6tf/1) · [License](https://creativecommons.org/licenses/by/4.0/) · [Frozen protocol](protocol/tandem-v1.json)

## How the two cells see the same sunlight

Rafieipour, Mohandes, Moaddeli and Kanani compute wavelength-dependent transmission to the lower cell using a multilayer transfer matrix. This accounts for interference, reflection and absorption in transport layers and lets the recombination layer affect the spectrum. They assemble a two-terminal device by adding subcell voltages at common current. HelioLoop adapts these two operations and passes depth-resolved generation directly to each SCAPS run. That avoids a second optical attenuation inside the electrical solver. [TMM-to-SCAPS paper](https://arxiv.org/abs/2308.01132) · [SCAPS manual, section 4.3](https://scaps.elis.ugent.be/SCAPS%20manual%20most%20recent.pdf)

- **Illumination and layers.** The solver integrates the complete ASTM G173 global-tilt spectrum on its original wavelength grid and normalizes it to 1,000 W/m². In propagation order, the stack is air / FTO / TiO₂ / CsSnBr₃ / rGO / Si emitter / Si base / Si BSF. Thin layers are coherent. Uniform silicon optical constants across its three doped regions and an index-matched rear boundary permit single-pass intensity decay through the thick silicon. The ideal interconnect has zero electrical voltage drop. Rear metal reflection, texture, luminescent coupling, and free-carrier absorption from layer-specific doping are outside this reconstruction.
- **Optical inputs.** Extinction follows `k = αλ/(4π)`. Silicon uses Solcore’s tabulated real index. The other four real indices are explicit constant approximations in the protocol. The model holds each first tabulated α in the ultraviolet and sets α to zero beyond the table’s long-wavelength edge. The CsSnBr₃ table spans only 400–748 nm. At 550 nm it gives α = 1.097 × 10⁶ m⁻¹, equivalent to about 24% single-pass absorption in 250 nm before interference or reflection. The distributed material file separately describes SCAPS absorption models. Substituting one of those models would define a different optical experiment.
- **Photon accounting.** Each spectral bin records reflected power fraction, absorption in all four films, net flux entering silicon, absorption in silicon, and rear escape. The entering-silicon column is an internal boundary. Collectable electron–hole generation uses above-gap absorption in CsSnBr₃ and silicon. Other absorption is a loss. The integrated depth profile must recover the independently summed active-layer photon absorption to 0.1%. The spectral energy balance must close to 10⁻⁸.
- **Solcore.** Each subcell has its own two-diode equivalent circuit. Dark-current and shunt terms are fitted at 300 K to the stage-4 standalone curve using fixed terminal series resistance. A nuisance fitted standalone photocurrent is recorded, then replaced by the integral of the appropriate coupled generation profile. All stage-6 and stage-7 points remain held out. Unit collection in the active regions is an explicit equivalent-circuit assumption.
- **SCAPS-1D.** The native bottom deck retains its emitter and BSF. The base is set to 130 µm. The top deck reconstructs FTO, TiO₂, CsSnBr₃ and rGO from the four material files, including their cm-to-SI conversions and bulk defects. It uses the template’s contact settings, ideal FTO/TiO₂ interface and estimated Gaussian traps at the absorber interfaces (10¹³ cm⁻², 0.85 eV and 10⁻¹⁹ cm² capture cross sections). The separate native jobs read the TMM generation tables in µm and m⁻³ s⁻¹. The code compares the exported applied generation to the requested profile on the native mesh. Forward and reverse sweeps use pyscaps. The recorded series resistance is applied once to the resulting curves using `V_terminal = V_internal − J_delivered × Rs`.
- **Two-terminal electrical assembly.** Both subcells carry the same terminal current. The software inverts each monotone generating branch, obtains `V₂T(J) = Vtop(J) + Vbottom(J)`, and evaluates maximum delivered power on the shared domain. It requires coverage of both intercepts. The full-device incident irradiance is the denominator for efficiency. The separate subcell Jsc values measure current supply under coupled illumination. Equality of terminal currents in series cannot establish that those supplies are matched.

## Gate and replay

The model chooses one ID from a locally generated list through the same LangGraph and local model interface as the single-junction system. The menu permits lookup, optical calculation, cell-specific Solcore or SCAPS runs, series assembly, and target locking as their prerequisites become available. Both exact-formula NOMAD queries and the reference and methodology records precede simulation. The agent can choose research actions at any point before a terminal outcome.

Both engines must reproduce all four tandem metrics and the held-out stage-6 subcell metrics. The absolute limits are **0.015 V Voc, 0.55 mA/cm² Jsc, 1.5 percentage points FF and 0.25 percentage points PCE**. The two engines must also agree within those limits on each subcell and the tandem. Each engine must have a top-to-bottom Jsc difference ≤0.50 mA/cm². The held-out tandem voltage RMSE must be ≤0.025 V at 10–90% of the published Jsc, in steps of 10%. An uncovered reference current fails that curve test. [Protocol](protocol/tandem-v1.json)

Only a passing reference with verified device inputs makes the target-lock action admissible. A numerical pass with incomplete provenance would have status `REFERENCE_INPUTS_INCOMPLETE`. Resolving the missing inputs requires a new versioned protocol and a fresh run. Once eligible, the agent records the published PCE plus 0.10 percentage points as the screening threshold. The admissible design variable is CsSnBr₃ thickness on the preregistered grid. Each change recomputes optics and both electrical subcells. The deterministic critic checks both efficiencies, current matching and cross-engine agreement. A failed baseline yields `REPRODUCTION_FAILED`, a failed dependency yields `BLOCKED`, and a completed grid without an accepted design yields `SEARCH_EXHAUSTED`.

On Windows with licensed SCAPS 3.3.12 installed, run the same launcher with the tandem switch. Verification of an existing journal needs the pinned Python dependencies. A live run uses the local planner and research services. Exit code 2 means that the research target was not reached. The launcher verifies the resulting journal even for a failed reproduction.

```powershell
.\Run-Study.ps1 -Tandem -RunDirectory .\runs\two-terminal
.\Run-Study.ps1 -Tandem -VerifyOnly -RunDirectory .\evidence\two-terminal
```

The SQLite hash chain covers tool arguments, model menus and replies, HTTP bodies, solver logs, native exports and numeric verdicts. Replay recalculates the normalized curves from raw SCAPS data, joins each pair again, and checks the critic and the reported state against the chronological tool history. Native SCAPS is obtained separately under the distributor’s licensing terms. [SCAPS-1D distribution](https://scaps.elis.ugent.be/)

