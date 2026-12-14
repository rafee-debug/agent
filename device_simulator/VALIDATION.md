# Numerical validation

HelioLoop was compared with the installed Ghent SCAPS 3.3.12 executable and, independently, with a fresh run of NIST Sesame's CdS/CdTe tutorial. The results below establish agreement for the specified inputs. They measure differences between numerical models. Experimental device validation and full SCAPS feature parity remain open.

![Measured J–V, EQE and capacitance comparisons](validation/reference-comparisons.png)

The upper panels show HelioLoop curves and native SCAPS samples. The lower panels retain the capacitance orientation control and the independent heterojunction experiment. [Vector figure](validation/reference-comparisons.pdf) · [Complete paired curves and reference arrays](validation/data)

## Matched native measurements

Each primary case uses a 0.4 µm n layer at 10¹⁷ cm⁻³ and a 4.0 µm p layer at 10¹⁶ cm⁻³, 300 K, two flat-band contacts with 10⁷ cm/s electron and hole surface speeds, and neutral midgap SRH lifetimes of 1 µs. Mobilities, gaps, densities of states, permittivities and absorption coefficients vary by material. These are controlled homojunction experiments. The perovskite case uses electronic transport only. The independent heterojunction experiment below uses different geometry and contacts.

The full-flux optical input is 3.2 × 10¹⁷ photons cm⁻² s⁻¹ at 650 nm, or 97.7943 mW/cm². SCAPS receives a depth-resolved generation file. HelioLoop integrates Beer–Lambert absorption over its finite volumes. Both sets of operating points use the same 40-point voltage grid and the same interpolation routine. These monochromatic efficiencies are specific to that source. SCAPS front-panel Voc and FF can differ slightly from the values recovered using the common analysis.

| Material | Jsc, HelioLoop / SCAPS (mA/cm²) | Voc, HelioLoop / SCAPS (V) | FF, HelioLoop / SCAPS (%) | PCE, HelioLoop / SCAPS (%) |
|---|---:|---:|---:|---:|
| Silicon | 36.4382 / 36.4411 | 0.51067 / 0.50948 | 79.142 / 79.040 | 15.059 / 15.006 |
| CdTe | 23.5446 / 23.5311 | 0.94676 / 0.94568 | 84.793 / 84.865 | 19.328 / 19.311 |
| CIGS | 23.4953 / 23.4845 | 0.67837 / 0.67746 | 81.804 / 81.794 | 13.332 / 13.307 |
| Perovskite | 17.5187 / 17.4914 | 1.17885 / 1.17781 | 82.525 / 82.588 | 17.427 / 17.398 |

Halving the silicon photon flux gave 18.2188 and 18.2203 mA/cm², respectively. HelioLoop's Voc fell by 17.69 mV, compared with 17.83 mV from the native exported curves. The dark control uses the same electrical parameters. Each case has its own input JSON, native-export hashes, complete current curve, Vmp, Pmp, profile differences, C–V and C–f curves. [Silicon](validation/data/silicon/comparison.json) · [Half flux](validation/data/silicon-half-flux/comparison.json) · [Dark](validation/data/silicon-dark/comparison.json)

The largest generating-region absolute current deviations on these grids were 1.007 mA/cm² for silicon, 0.412 for CdTe, 0.548 for CIGS and 0.173 for perovskite. Agreement at Jsc alone understates the differences elsewhere on each curve. At 0.78 V on the full-flux silicon case, the 40-cell-per-layer result was 328.88 A/cm² against 332.89 A/cm² in SCAPS. This high-injection test extends well beyond power generation. Refining to 160 cells per layer gave 328.58 A/cm². The residual disagreement persists under refinement. Constants, boundary approximations and high-injection assumptions merit separate controls before attributing it to a specific cause. [Full silicon curve](validation/data/silicon/jv.csv) · [Mesh sequence](validation/mesh.csv)

## Carrier and small-signal comparisons

For the four illuminated full-flux controls, the short-circuit conduction-band RMS difference was 0.41–0.63 meV at the Python node positions. Silicon had RMS log₁₀ differences of 0.011 for electron density and 0.065 for hole density. The integrated absolute difference in the silicon recombination profile was 0.43% of the integrated native magnitude. All four bands and quasi-Fermi energies, carriers, field, carrier currents, generation and recombination are available in the native profile array. Its column order is depth in µm, Ec, Fn, Fp, Ev in eV, n and p in cm⁻³, field in V/cm, Jn and Jp in mA/cm², and G and R in cm⁻³ s⁻¹. Python returns spatial currents along increasing depth. SCAPS' terminal sign is documented in each export. [Comparison calculation](validation/compare.py)

SCAPS produced strongly orientation-dependent small-signal results. With n on the left and the voltage applied on the right, it reported −0.0027915 nF/cm² for illuminated silicon at 100 kHz and zero DC bias. HelioLoop gave 31.8132 nF/cm². A second SCAPS run reversed the layer order, applied the voltage to the left and reflected the generation profile. It gave 31.9306 nF/cm². In the dark, reflection changed the native value from 0.000000261 to 31.9349 nF/cm². A separate uniform dark slab gave 34.1652 nF/cm² in either native orientation against 34.0832 in HelioLoop. The orientation control locates the discrepancy in the native comparison setup or solver response to that setup. It does not identify an internal cause.

Across the four full-flux controls, the largest differences from **reflected** native C–V curves at 100 kHz were 0.222 nF/cm² for silicon, 0.095 for CdTe, 0.168 for CIGS and 0.091 for perovskite. Both native orientations are retained. The C–f curves cover 1 kHz to 1 MHz at zero DC bias. The dark EQE comparison uses 19 wavelengths from 400 to 1300 nm and the same step absorption law on both sides. The largest absolute difference was 0.000515 electrons per incident photon. The simple absorption law explains the flat above-gap plateaus. Wavelength-dependent measured absorption needs additional validation. [Silicon original C–V](validation/data/silicon/cv.csv) · [Reflected C–V](validation/data/silicon/reflected_cv.csv) · [Dark EQE](validation/data/silicon/qe.csv)

## Independent published-model comparison

The NIST Sesame tutorial 2 solves a 25 nm CdS / 4 µm CdTe junction with an ohmic left contact, a 5.0 eV right work function, finite surface velocities and exponential generation. We ran the original tutorial from commit `e2769a9d15c64415a87a5cfb566cbf2f3dac309f` with NumPy 1.26.4 and SciPy 1.13.1. HelioLoop used the same electrical parameters, an integrated tabulated generation profile, 80 cells per layer and the tutorial's 21 voltages. A sign conversion puts both outputs in the consumer convention. This is a reproduction of an independent published software example. It uses the tutorial's specific inputs. [NIST tutorial source](https://github.com/usnistgov/sesame/blob/e2769a9d15c64415a87a5cfb566cbf2f3dac309f/examples/tutorial2/1d_heterojunction.py) · [Gaury et al. paper](https://pmc.ncbi.nlm.nih.gov/articles/PMC7047709/)

| Quantity | HelioLoop | Sesame |
|---|---:|---:|
| Jsc (mA/cm²) | 14.8590 | 14.8683 |
| Voc from the shared grid (V) | 0.88434 | 0.88442 |
| FF (%) | 78.708 | 78.712 |
| Maximum power (mW/cm²) | 10.3425 | 10.3505 |

The full-curve current RMS difference was 0.1501 mA/cm² over 0–1 V. The tutorial supplies G(x) without a uniquely defined incident power, so its comparison omits efficiency. [Reference samples](validation/sesame_tutorial_reference.csv) · [Paired curve](validation/sesame_tutorial_comparison.csv) · [Runnable project](examples/cds-cdte.json)

## Saygili baseline diagnostics

The [archived failure](../evidence/device-baseline-20261210/result.json) used one harmonic-mean speed per interface and applied the whole sink to the first cell on the right. The closest geometry above is the Sesame CdS/CdTe heterojunction. The perovskite control is the closest material. Neither has an active sheet. Neither can establish a capture velocity for this device.

For the [published deck](../reference/published.scaps), the importer now supplies the four electron and hole capture speeds at each boundary and the trap energy above the higher valence edge. The solver uses a common sheet occupancy, interpolates carrier activities through the two half-cell drift resistances and conserves the electron and hole sinks separately. Projects with only `interface_s` keep the previous one-sided model.

The [short-circuit samples](validation/data/saygili-short-circuit.json) come from a separate SCAPS 3.3.12 export with the original deck and its specified spectrum. To reproduce the samples, place the unchanged deck in the SCAPS definition directory as `pvcase.scaps` and run the following script in a private installation.

```text
load allscapssettingsfile pvcase.scaps
clear actions
action light
calculate short_circuit_only
save results.eb case.eb
```

The bulk rows on each side of the two boundaries give the carrier densities. The interface table gives the sheet current. The generation samples use both endpoints and the mesh point nearest the midpoint of each layer. The diagnostic evaluates both SRH laws at those exported densities. This local comparison tests the constitutive law separately from the full transport solve.

| Interface | One-sided estimate (mA/cm²) | Two-sided estimate (mA/cm²) | Native sheet current (mA/cm²) |
|---|---:|---:|---:|
| Perovskite / C60 | 2.8142 × 10⁻⁷ | 0.0421935 | 0.0421849 |
| C60 / BCP | 1.8970 × 10⁻¹⁴ | 3.0410 × 10⁻⁸ | 3.0407 × 10⁻⁸ |

The [one-sun photon bins](../reference/one-sun-photons.csv) derive from `AM1_5G 1 sun.spe` (Hulstrom, Bird and Riordan, Solar Cells 15, 365–391, 1985, as binned by SCAPS). The input SHA-256 matches the contact-study journal and is recorded in the sample file. Each bin already contains integrated W/m². Convert each to photons/cm²/s by multiplying by 10⁻⁴ and dividing by hc/λ, then retain 12 significant digits. The deck illuminates from the left through a 0.82 filter. Treating `internal Rfront` as a rear reflection added an unsupported return pass. The single-pass reconstruction uses the [SCAPS square-root absorption law and subgap tail](https://scaps.elis.ugent.be/SCAPS%20Application%20Note%20Absorption%20Models.pdf), with a tangent join for the 2.5 meV absorber tail.

The 0.2% relative sample checks allow for finite precision, interpolation and physical constants. The integrated photon check allows 0.05% for trapezoidal quadrature. These checks cannot grant a baseline pass. The [unchanged protocol](../protocol/benchmark-device-v1.json) evaluates the independent J–V curves. At 3.67 Ω·cm² the corrected Python solver gave 0.696576 V, 22.65357 mA/cm², 59.45638% FF and 9.38218% PCE. This is a numerical comparison for one deck.

## Analytical and numerical checks

The test suite checks exact uniform-slab conductance and dielectric capacitance, equilibrium mass action, zero-flux detailed balance, the abrupt-junction built-in potential, discrete Gauss's law, electron and hole continuity, integrated optical absorption and series/shunt terminal relations. Differential EQE and low-frequency conductance are checked against independent perturbations of the nonlinear DC solution. Additional tests exercise charged-trap neutrality, local mesh refinement, the Gummel option, a band offset, temperature and recombination dependencies, project serialization, data import and parameter workflows. Experimental agreement of the charged-trap AC dispersion or neutral interface sheet model has yet to be established.

On the silicon control, increasing the mesh from 80 to 160 cells per layer changed Jsc by 0.0050 mA/cm². At 0.4 V on the 160-cell mesh, the face-to-face current spread was 5.9 × 10⁻¹¹ A/cm². The integrated Gauss-law imbalance was 3.8 × 10⁻²² C/cm². A separate 12-cell-per-layer case at 0.1 V and 1% illumination gave −0.360963 mA/cm² with both Newton and Gummel methods. The last bias continuation needed 42 cumulative iterations for Newton and 69 for Gummel including the route from equilibrium. [Mesh data](validation/mesh.csv) · [Analytical tests](tests/test_device.py) · [Extended tests](tests/test_extended.py)
