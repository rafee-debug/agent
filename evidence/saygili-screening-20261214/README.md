# Saygili screening data · 14 December 2026

[Locked protocol](../../protocol/benchmark-device-v1.json) · [Device source](https://doi.org/10.1039/D5DT02879E) · [Campaign code](https://github.com/rafee-debug/agent/tree/d41d00c016158608c15271cf3d5d3e642ef884ed) · [Journal](journal.sqlite3) · [Raw events](events.jsonl) · [Machine verdict](result.json)

## Replay

Run from the repository root or the extracted package root. The first command uses only the Python 3.12 standard library. The second uses the project environment in [requirements.lock](../../requirements.lock). Both replay commands work offline.

```sh
python evidence/saygili-screening-20261214/verify_export.py
python -m pvagent verify --run-dir evidence/saygili-screening-20261214
```

The first command checks the [file hashes](SHA256SUMS), SQLite hash chain and JSONL export. It recalculates each operating point, applies the locked numerical gates and checks each acceptance decision. The second runs the repository verifier against the original inputs, simulator exports and critic events. See [verification.json](verification.json) for the recorded head and [provenance.json](provenance.json) for the source commit and model hashes.

## Journal index

| Call | Resistance (Ω·cm²) | Engine | Curve samples | Critic event | Other raw files |
|---|---:|---|---:|---:|---|
| 29 | 3.67 | Solcore | [1,921](calls/0029-solcore/curve.csv) | 31 | [Log](calls/0029-solcore/solver.log) |
| 35 | 3.67 | helioloop_device | [141](calls/0035-helioloop_device/curve.csv) | 37 | [Native](calls/0035-helioloop_device/native.json) · [Project](calls/0035-helioloop_device/project.json) · [Definition](calls/0035-helioloop_device/source.def) · [Log](calls/0035-helioloop_device/solver.log) |
| 41 | 1.94 | Solcore | [1,921](calls/0041-solcore/curve.csv) | 43 | [Log](calls/0041-solcore/solver.log) |
| 47 | 1.56 | Solcore | [1,921](calls/0047-solcore/curve.csv) | 49 | [Log](calls/0047-solcore/solver.log) |
| 53 | 1.56 | helioloop_device | [141](calls/0053-helioloop_device/curve.csv) | 55 | [Native](calls/0053-helioloop_device/native.json) · [Project](calls/0053-helioloop_device/project.json) · [Definition](calls/0053-helioloop_device/source.def) · [Log](calls/0053-helioloop_device/solver.log) |

The agent selected from the 0.20–3.67 Ω·cm² domain at 0.01 Ω·cm² resolution. Event 37 validated both reference runs. Solcore fell below 10.00% at 1.94 Ω·cm², so the agent did not schedule a second solver there. Event 49 still had an empty `accepted_designs` list. After the same-resistance cross-check, event 55 recorded `accepted_designs = [1.56]`. Event 56 closed the campaign with `TARGET_MET`. The stopping rule ends the search on acceptance. Untried grid points have no measurements.

## Data files

- [Calls](tables/calls.csv), [planner menus and selections](tables/planner_options.csv), [HTTP exchanges](tables/http_exchanges.csv), [NOMAD records](tables/nomad_entries.csv) and [original response bodies](http/). Every `call` is a journal event number. The [JSONL file](events.jsonl) includes the complete payloads and hash links for all 56 events.
- [Measurements](tables/measurements.csv), [critic events](tables/critic_events.csv) and [all four-metric comparisons](tables/tolerance_checks.csv). Empty cells denote unavailable results at that event. FF and PCE are percentages. Differences and margins use percentage points.
- [All J–V and power samples](tables/curves.csv) and [paired native and normalized samples](tables/device_native_samples.csv). Sample numbers start at zero. Terminal voltage is in V, delivered current density in mA/cm² and delivered power density in mW/cm². Power is the recorded voltage times current without interpolation. The two intercepts use linear interpolation. The maximum uses the highest sampled power in the generating quadrant.
- [Solcore parameters](tables/solcore_parameters.csv). The fitted current densities use A/m² and shunt resistance uses Ω·m². The fit error uses mA/cm². The log includes an optional RCWA availability warning. The two-diode calculation uses no RCWA optics.
- [Device sweeps](tables/device_sweeps.csv), [layers](tables/device_layers.csv), [bulk traps](tables/device_bulk_traps.csv), [interface traps](tables/device_interfaces.csv) and [generation profiles](tables/device_generation.csv). Indices start at zero. Energies use eV, densities cm⁻³, mobility cm²/(V·s), capture speeds cm/s and lifetimes s. Each input project preserves all settings.
- The native files retain the generic right-contact operating-point notice. The [published adapter](../../pvagent/device_simulator/published.py) uses left-contact bias for this deck. It converts every sample using `V = -terminal_voltage_V` and `J = 1000 × current_density_A_cm2` before the campaign computes metrics. Both replay checks compare the converted samples with the saved curves.

## Figures

| Data | PNG | SVG |
|---|---|---|
| Operating range | [Current and power](figures/01-operating-range.png) | [Vector](figures/01-operating-range.svg) |
| Complete voltage sweeps | [All five curves](figures/02-full-sweeps.png) | [Vector](figures/02-full-sweeps.svg) |
| Measured efficiencies and peak power | [Screening points](figures/03-screening.png) | [Vector](figures/03-screening.svg) |
| Optical inputs for both device calls | [Generation profiles](figures/04-generation.png) | [Vector](figures/04-generation.svg) |

The tabular exports and figures derive from the recorded calls. The full sweeps include reverse bias and power consumption. The two generation profiles coincide. Original journal files, solver logs (including empty logs), raw response bodies and per-call curves are preserved byte for byte.
