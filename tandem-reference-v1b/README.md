# January tandem reproduction with the active CsSnBr₃ absorption law (v1b)

This computational candidate-screening attempt uses the January CsSnBr₃/silicon device at 250 nm top-absorber and 130 µm silicon-base thickness. The only difference between the v1 and v1b protocol objects is the new `cssnbr3_absorption_source` field. Both use the same reference curves, spectral normalization, optical geometry, electrical models, acceptance tolerances and current-matching gate. The two attempts have separate journals. [v1b protocol](../protocol/tandem-v1b.json) · [v1 protocol](../protocol/tandem-v1.json) · [January dataset](https://data.mendeley.com/datasets/v8jhf7r6tf/1)

## Reproduction result

**`REPRODUCTION_FAILED`**. The deterministic critic returned `reproduction.passed: false`. The agent completed both series curves; the target remained null and the screened-design set was empty. The 250 nm absorber generated 16.69392 mA/cm² in the shared TMM, up from 4.71604 in v1. This closes 71.08% of the original gap to the published 21.567 mA/cm². The maximum optical energy-balance residual was 3.33 × 10⁻¹⁶. [v1b verdict, checks and measurements](../evidence/two-terminal-v1b/result.json) · [v1 measurements](../evidence/two-terminal/result.json)

| Engine | Top absorbed / ideal generation (mA/cm²) | Shortfall from 21.567 (mA/cm²) | Within ±0.55? | Top collected Jsc (mA/cm²) | Bottom collected Jsc (mA/cm²) | Tandem Jsc (mA/cm²) | Tandem PCE (%) |
|---|---:|---:|:---:|---:|---:|---:|---:|
| Solcore | 16.69392 | 4.87308 | No | 16.69392 | 13.12474 | 13.12474 | 20.93809 |
| Native SCAPS-1D | 16.6921 | 4.8749 | No | 16.70168 | 13.03812 | 13.03871 | 22.15414 |

Solcore takes the depth-integrated TMM current as its equivalent-circuit photocurrent. SCAPS receives the same generation profile and reports its own ideal optical current in the native export. Collected currents come from the terminal J–V curves. The top-to-bottom collected-current differences, 3.56918 and 3.66355 mA/cm² respectively, both exceed the locked 0.50 mA/cm² matching tolerance. The critic compares subcell operating points with the individual archived curves and tandem operating points with the published tandem metrics. [Native top-cell export](../evidence/two-terminal-v1b/calls/0070-scaps/forward.iv) · [Numeric checks](../evidence/two-terminal-v1b/result.json) · [Locked tolerances](../protocol/tandem-v1b.json)

## Absorption input

The selected pure-A (`y=0`) entry in the archived material reads `from model`. The TMM evaluates the five terms stored in that block on the incident wavelength grid. It sums the constant background, the above-gap step, the traditional square-root term and both power laws, then converts cm⁻¹ to m⁻¹. The protocol retains the 1.75 eV threshold for carrier generation. [Material file](../tandem-reference/Parameters%20CsSnBr3.material) · [Optical implementation](../pvagent/two_terminal/optics.py) · [v1b input hashes](source-hashes.json)

| Wavelength | Implemented α (m⁻¹) | Native SCAPS export (m⁻¹) |
|---|---:|---:|
| 550 nm | 16,102,600 | 16,104,975 |
| 650 nm | 12,999,616 | 13,001,494 |

The native comparison comes from a separate internal-generation probe in SCAPS 3.3.12, sampled inside the absorber. It is a pointwise check on the material law. The device run uses external TMM generation in both electrical engines. The analytic law retains its 100 m⁻¹ sub-gap background as passive absorption, while the probe export reports zero below the gap. Sub-gap photons contribute no top-cell carriers. [Native absorption export](native-pure-A.abs) · [Regression checks](../tests/test_tandem_v1b.py)

## Native silicon sweep

Stronger top-cell absorption makes silicon the current-limiting subcell. To reach zero tandem voltage, its simulated reverse bias must offset the top cell’s forward voltage at the common current. In the first v1b run, the archived n-side-left orientation converged on the forward branch but stopped on the reverse sweep. The journal records `BLOCKED`. [Initial result](../evidence/two-terminal-v1b-initial/result.json) · [Initial native silicon forward sweep](../evidence/two-terminal-v1b-initial/calls/0064-scaps/forward.iv)

The completed native silicon solve uses the p-side-left coordinate recommended in §5.4 of the SCAPS manual. It reverses the order of the uniform silicon layers and their symmetric interfaces, swaps the contacts and voltage reference, and supplies the external generation at the reflected coordinate, *x′ = d − x*. Across all 76 common forward-bias samples, the largest absolute current-density change between coordinate choices was 0.00132 mA/cm². The reflected deck reached −1.22 V in the reverse sweep. Its applied generation profile agreed with the requested solver-frame profile to a relative integrated absolute error of 8.6 × 10⁻⁸. [Native input, generation and forward/reverse exports](../evidence/two-terminal-v1b/calls/0064-scaps) · [Simulator adapter](../pvagent/two_terminal/scaps.py)

## How much current can dispersion plausibly recover?

The four front films use constant real indices. The January archive includes spectral absorption coefficients, material decks, filtered irradiance and device curves. Its inventory contains no wavelength-resolved real refractive index for any of the four films. The material decks' electrical permittivity does not give an optical dispersion curve. [Archive inventory](../tandem-reference/README.txt) · [Fixed indices](../protocol/tandem-v1b.json)

| Film | v1b real index | Wavelength-resolved evidence available outside the archive |
|---|---:|---|
| FTO | 1.90 | Ellipsometry-derived dispersion curves for differently doped FTO are plotted in supplementary Fig. S2. The source models a graded coating. [FTO optical characterization, Fig. S2](https://cronfa.swan.ac.uk/Record/cronfa52738/Download/52738__16418__0f7ee576d73140af84b2544fd17901bf.pdf#page=17) |
| TiO₂ | 2.40 | Siefke et al. provide numerical *n,k* across the solar range for a 350 nm atomic-layer-deposited film. The archived device specifies a 45 nm layer. [Author-supplied TiO₂ data and measurement conditions](https://refractiveindex.info/?shelf=main&book=TiO2&page=Siefke) |
| CsSnBr₃ | 2.13 | Chen et al. give a calculated dispersion curve for cubic CsSnBr₃ in Fig. S3. A measurement of *n*(λ) for the archived absorber was not identified. [First-principles optical constants](https://doi.org/10.1002/eom2.12201) |
| rGO | 2.00 | Visible-range ellipsometry on a reduced graphene oxide film gives a dispersive real index up to 2.6. The reduction state matters when transferring the curve to this stack. [Il’in et al., thin-film ellipsometry](https://doi.org/10.1364/JOT.93.000121) |

With the locked spectrum, the incident photon supply above 1.75 eV is **21.05385 mA/cm²** if every photon generates a collected pair. The figure follows from summing each incident power bin times its wavelength and multiplying by *q/(hc)*, with wavelength in metres and a factor of 1/10 for A/m² to mA/cm². Applying the same weights to each spectral fraction gives the budget below. The silicon entry is the flux crossing the rGO/Si interface and is counted once. [Spectral budget](../evidence/two-terminal-v1b/calls/0053-optics/spectral-budget.csv)

| Destination above the top-cell gap | Photon-equivalent current (mA/cm²) |
|---|---:|
| Reflected by the stack | 2.36245 |
| Absorbed by FTO | 1.49516 |
| Absorbed by TiO₂ | 0.14418 |
| Absorbed by CsSnBr₃ | 16.69353 |
| Absorbed by rGO | 0.00054 |
| Entering silicon | 0.35799 |

Recovering every reflected photon in the absorber would bring its spectrally integrated current to only **19.056 mA/cm²** if the other losses stayed fixed. Dispersion can also redistribute the internal field and parasitic absorption, so the reflection budget alone does not bound that broader effect. Even perfect top-cell absorption falls **0.51315 mA/cm²** below the 21.567 reference center under the locked spectrum and cutoff. Reaching the lower tolerance edge of 21.017 would require absorbing **99.825%** of all above-gap photons in CsSnBr₃, leaving just **0.03685 mA/cm²** for all other channels combined. These bounds give no basis for expecting film-specific dispersion to close the gap. Its actual effect, including its sign, would require a separately specified optical calculation. [Locked reference and tolerance](../protocol/tandem-v1b.json) · [Spectral fractions](../evidence/two-terminal-v1b/calls/0053-optics/spectral-budget.csv)

## Reproduce or replay

From a full Git checkout, the first command launches a fresh v1b campaign with the Windows SCAPS installation. The second replays the recorded campaign, verifies its artifact hashes and recomputes the operating points, series curves and critic verdict. Earlier journals replay with their recorded implementation from local Git history.

```powershell
.\Run-Study.ps1 -Tandem -TandemProtocol v1b -RunDirectory .\runs\january-v1b
.\Run-Study.ps1 -Tandem -TandemProtocol v1b -VerifyOnly -RunDirectory .\evidence\two-terminal-v1b
python -m unittest discover -s tests -v
```
