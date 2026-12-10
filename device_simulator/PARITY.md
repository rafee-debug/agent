# Capability matrix and development roadmap

This matrix distinguishes implemented workflows, the scope of their verification and the remaining work required for SCAPS-equivalent studies. [Measurements and figures](VALIDATION.md) · [Ghent feature descriptions](https://scaps.elis.ugent.be/)

| Capability | Delivered scope and evidence | Open work |
|---|---|---|
| Poisson, drift–diffusion and carrier continuity | 1D finite volumes with exponential fitting, sparse Newton and Gummel. Analytical slab, junction, current and charge tests. | Wider convergence and conditioning benchmarks. |
| Multilayers and heterojunctions | Piecewise band edges, density of states, dielectric and mobility jumps. Recomputed CdS/CdTe tutorial curve and equilibrium tests. | Thermionic transfer and validation at larger discontinuities. |
| Doping, materials and temperature | Fully ionized donors/acceptors, constant or linear net doping, editable material presets, thermal voltage and trap statistics. | Composition-dependent profiles, measured temperature laws, degenerate statistics and a curated material database. |
| Contacts and parasitics | Flat-band or work-function potential; independent fixed or finite-velocity carrier exchange; area-normalized series and shunt terms. | Contact tunneling, field lowering and additional interface-specific contact models. |
| Bulk defects and recombination | Multiple discrete neutral SRH lifetimes or donor/acceptor levels, occupation charge, radiative and Auger coefficients. Dark balance and derivative checks. | Multivalent levels, continuous density distributions and independent defect-spectroscopy validation. |
| Interface defects | Effective neutral midgap sheet SRH speed on the right side of an interface. | Two-sided capture, charged interface sheets, distributed energies and matched quantitative validation. |
| Optical generation | Photon bins, irradiance CSV, absorption tables, Beer–Lambert attenuation and imported depth-dependent generation. Checks integrated absorption and EQE response. | Internal coherent thin-film optics, textured scattering and integrated standard-spectrum library. Existing HelioLoop optical solvers can supply G(x). |
| Dark/light J–V and operating points | Full terminal curves, Voc, Jsc, MPP, FF and PCE; four families of native homojunction controls and a NIST heterojunction. | Full published production stacks, high-injection discrepancies and interlaboratory comparisons. |
| Bands, field, densities, currents and rates | Spatial arrays and interactive plots, native band/profile comparison and conservation checks. | Sub-cell resolution of two-sided interface states and richer recombination decomposition in the UI. |
| EQE, C–V and C–f | Differential optical response and complex small signal including displacement and charged-trap relaxation. Native dark EQE, two AC orientations, analytical slab and DC finite differences. | Bias-light EQE with measured spectra, calibrated trap-dispersion benchmarks and built-in admittance extraction. |
| Mesh and stabilization | Layer boundaries, graded or explicit faces, local curvature-driven bisection, global convergence check, bias/light continuation and configurable tolerance. | Automatic refinement to independent tolerances for every spatial observable. |
| Desktop and agents | Native Tk/Matplotlib designer and plots, layer/material settings, project files, floating-point exports and headless project-dictionary tool. | Richer defect editing, saved measurement sessions and queue management. |
| Sweeps, batches and optimization | One-parameter sweep, finite-difference sensitivity, bounded power optimization, streamed programmatic results. | Persistent multi-parameter queues, global optimization and distributed orchestration. |
| Device interchange | Versioned JSON, layer/spectrum CSV, SCAPS generation profiles, restricted electrical .def import. | Full .scaps action lists, all .def variants, optical library resolution and faithful legacy-project migration. |
| Native deployment | Per-platform PyInstaller bundles, numerical tests and desktop measurement smoke tests in Actions. | Monterey 12 deployment verification, signed/notarized distribution and wider user hardware tests. |
| Tunneling | Outside the implemented transport equations. | Field-dependent intra-band, contact and trap-assisted tunneling with reference barrier sweeps. |
| Metastability | Trap occupancy responds to small signals. Structural transitions and preconditioning histories require a separate model. | Kinetic charge-state transitions, illumination/thermal history, and published CIGS metastability benchmarks. |

## Remaining development sequence

1. Extend independent reference measurements to full CIGS, CdTe and perovskite heterostructures with measured optical constants, interfaces and contacts. Record geometry, orientation, sign convention and actual operating condition for each export.
2. Resolve high-forward-current deviations on matched geometries using separate controls for boundary transport, statistics and material temperature dependence. Add native complex-admittance benchmarks with known charged-trap time constants.
3. Implement thermionic and WKB-based interface transport with detailed-balance, barrier-width and current-continuity tests. Validate intra-band and trap-assisted tunneling independently before using either in efficiency comparisons.
4. Introduce metastable defect kinetics and preconditioning protocols. Validate equilibrium occupation, relaxation times, temperature response, and forward/reverse histories against published models and native exports.
5. Expand legacy-deck import, persistent batch management and multivariable optimization. Complete installation tests on Monterey Intel and Apple Silicon before specifying a minimum supported packaged macOS version.
