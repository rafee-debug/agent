# HelioLoop Device Simulator

Build a layer stack, solve the coupled electrostatic and transport equations, and inspect the device at individual operating points. The desktop application and Python API use the same engine. The six matched SCAPS cases include dark and illuminated silicon, CdTe, CIGS and a perovskite homojunction. A separate CdS/CdTe heterojunction reproduces the NIST Sesame tutorial. [Validation and measured differences](VALIDATION.md) · [Capability matrix and roadmap](PARITY.md) · [Equations and conventions](MODEL.md)

## Install and launch

From the HelioLoop repository root, use Python 3.12 in an environment with Tcl/Tk. On a Debian or Ubuntu system with a distribution Python, the Tk binding is available as `python3-tk`. Python.org Windows and macOS installers offer Tk. A headless environment needs only NumPy and SciPy.

```sh
python -m pip install "./device_simulator[desktop]"
helioloop-device
```

The Device simulator GitHub Actions workflow produces desktop bundles for the OS and CPU architecture named on each successful artifact. Extract the whole archive. Windows starts with `HelioLoop-Device.exe`, Linux with `HelioLoop-Device`, and macOS with the app bundle. The macOS build selects Monterey wheels and checks the deployment target of every bundled Mach-O executable and library against macOS 12.0 on Intel and 12.3 on Apple Silicon. The ARM64 SciPy wheels contain binaries built for 12.3, including older releases whose wheel filenames also say `macosx_12_0`. The build runs a desktop measurement on each available runner. Runtime compatibility on Monterey itself still needs an on-device test. The macOS apps are distributed without Developer ID signing or notarization. [Build runs and artifacts](https://github.com/neomchain/HelioLoop/actions/workflows/device-simulator.yml)

## First measurement

Open `device_simulator/examples/silicon.json` in the desktop app. The starting plot shows the band edges from the input electron affinities and band gaps at zero electrostatic potential. Select **J–V curve** and **Run measurement** for the self-consistent result. Use **Energy bands** for the calculated bands and quasi-Fermi levels at the selected profile bias. The toolbar offers pan, zoom and figure export. **Export CSV** writes the displayed coordinates and units.

Double-click a layer to edit its electronic parameters, absorption and SRH levels. Add, remove or reorder layers in the structure panel. The settings editor accepts JSON arrays for tabulated quantities and `null` for optional values. The **Import** menu accepts a layer-stack CSV, an irradiance spectrum CSV, a SCAPS generation file or the supported electrical subset of a SCAPS definition. SCAPS electrical imports start in the dark. Add measured absorption and illumination, or import a generation profile to run an illuminated device.

For the supplied 0.4 µm emitter and 4 µm base, the default 650 nm illumination is monochromatic. A calibrated broadband efficiency measurement needs its actual irradiance spectrum or an independently documented incident-power density. The reference projects and their geometry, contact speeds and optical inputs are saved under [validation/data](validation/data).

## Automated use

```sh
helioloop-sim example silicon.json
helioloop-sim run silicon.json results --start 0 --end 0.62 --points 81 --profile-bias 0.4
helioloop-sim import-def device.def electrical.json --temperature 300
```

A CLI run creates a new output directory containing the project, terminal J–V data, node and face profiles, incident power, operating points and a current-continuity diagnostic. Use a fresh output path for each experiment.

```python
import numpy as np
from helioloop_device import Device, Project, LinearResponse, metrics, sweep

project = Project.load("device_simulator/examples/silicon.json")
device = Device(project)
curve, states = sweep(device, np.linspace(0.0, 0.62, 81))
result = metrics(curve, device.incident)
nodes, faces = device.profile(states[0])
small_signal = LinearResponse(device, states[0])
eqe = small_signal.eqe([450., 650., 850.])
admittance = small_signal.admittance(1e5)
capacitance_F_cm2 = admittance.imag / (2 * np.pi * 1e5)
```

| API | Inputs and returned quantities |
|---|---|
| `Project.from_dict`, `to_dict`, `load`, `save` | Version 1 JSON projects. A layer holds geometry, band parameters, doping, transport and recombination constants. |
| `Device.solve(voltage, light, previous)` | Internal voltage in V, nonnegative optical multiplier and an optional previous state from the same device. Returns the converged state or raises `ConvergenceError`. |
| `sweep(device, biases, light)` | Internal bias sequence. Returns an array of external voltage in V and current into the right contact in A/cm², plus the corresponding states. |
| `metrics(curve, incident)` | Interpolates Jsc and Voc and finds the maximum delivered power on the piecewise-linear curve. Requires coverage through short and open circuit. Incident power uses W/cm². A coarse voltage grid can bias the result. |
| `device.profile(state)` | Node arrays contain depth, potential, band edges, quasi-Fermi levels, free carriers, generation and recombination. Face arrays contain depth, field and carrier currents in the increasing-depth direction. |
| `LinearResponse` | Complex terminal admittance in S/cm² at a frequency in Hz, or differential EQE in collected electrons per incident photon at specified wavelengths in nm. |
| `batch`, `sensitivity`, `optimize` | One project or layer parameter at a time. Supply biases, zero-based layer index or `None` for a project parameter, then values, a centered finite-difference interval, or bounded power-optimization limits. Endpoints participate in optimization. |
| `refine`, `adapt` | Global current-convergence checks or local subdivision using curvature of the dimensionless solution variables. Solve the returned adaptive device to obtain its new state. |
| `pvagent.device_simulator.simulate` | Optional HelioLoop agent tool. From the repository root, pass a project dictionary and a list of internal voltages. Returns JSON-compatible terminal data, power density, metrics and a conservation diagnostic. |

```python
from helioloop_device import batch
from pvagent.device_simulator import simulate

observation = simulate(project.to_dict(), np.linspace(0, 0.62, 81).tolist())
for resistance, result in batch(project, np.linspace(-0.05, 0.65, 81),
                                None, "series", [0., 0.5, 1.]):
    print(resistance, result["Pmp_W_cm2"])
```

For independent projects, the caller can dispatch one project per worker process. Each solver instance owns its mesh and state. The existing HelioLoop research campaigns retain their locked solver identities and acceptance criteria.

## Input formats

| Input | Convention |
|---|---|
| Layer CSV | Header includes `name,width_um,doping`. Optional columns use other `Layer` field names. Donor doping is positive in cm⁻³. A different `doping_end` specifies a linear profile. |
| Irradiance CSV | Header `wavelength_nm,irradiance_W_m2_nm`. Increasing wavelengths, nonnegative spectral irradiance. Trapezoidal wavelength weights convert the samples into photon bins. |
| Project spectrum | Each pair is wavelength in nm and **integrated photons per cm² per second in that bin**. Light enters at the first layer. |
| Absorption | A table of wavelength in nm and coefficient in cm⁻¹. Linear interpolation within its span, zero outside. A constant `alpha` with a band-gap cutoff is the simple alternative. |
| External generation | SCAPS `.gen` uses µm and m⁻³ s⁻¹. Native JSON uses µm and cm⁻³ s⁻¹. Supply the whole device depth. The solver integrates the piecewise-linear profile over each volume. Set `profile_incident_power` in W/cm² to calculate PCE. |
| SCAPS electrical definition | Separate `.def`, uniform pure-A layers, single-level homogeneous bulk traps, flat-band or specified work-function contacts, right-contact bias and consumer current sign. The conversion translates SI inputs, neutral and charged lifetimes, and supported terminal resistances. Optical settings and action lists require separate configuration. Active tunneling, unsupported grading and interface-recombination sections raise errors. |

## Development and reproduction

From `device_simulator/`, install `python -m pip install -e ".[desktop,test]"`. Run `python -m pytest -q` and `python launch.py --smoke-test` with a display. The second command launches the actual desktop components, runs a 41-point measurement and verifies that plotted data exist. Linux CI supplies a virtual display with Xvfb. Test the original HelioLoop suite from the repository root with its own `requirements.lock` and `python -m unittest discover -s tests -q`.

Run `python -m validation.compare`, `python -m validation.mesh`, `python -m validation.sesame_tutorial` and `python -m validation.plot` to regenerate the comparison files and figure from the archived measurements. The validation guide gives the commands for fresh reference runs. The simulator executes offline after installation.

NumPy handles vector operations, SciPy solves sparse systems and bounded optimization, and Matplotlib provides interactive Tk plots and vector export. Tk avoids a second GUI runtime in the application bundle. Numba, Pandas, PySide6 and PyQtGraph are possible alternatives for measured bottlenecks or different UI requirements. No comparative performance claims for those libraries are made.
