# Device equations and numerical implementation

Depth increases from the left contact to the right. Positive external current enters the right contact. The solver uses centimetres, seconds, volts, electronvolts and amperes. Thermal voltage is `VT = kBT/q`. Effective band parameters and mobilities are supplied at the simulation temperature. The solver assumes nondegenerate Boltzmann statistics, the Einstein relation, complete ionization, isothermal transport and a one-dimensional cross section.

## DC solution

The three unknowns per site are electrostatic potential and the electron and hole quasi-Fermi energies in thermal units. With energy measured from a common reference, electron density is `Nc exp[(EFn − Ec)/kBT]` and hole density is `Nv exp[(Ev − EFp)/kBT]`. The material electron affinity and electrostatic potential set the conduction-band edge. The valence-band edge is lower by the local band gap. The residuals implement

```text
d(ε dψ/dx)/dx + q (p − n + ND − NA + ρtrap/q) = 0
dJn/dx − q (R − G) = 0
dJp/dx + q (R − G) = 0.
```

Cell centres store charge and generation. The two zero-volume boundary sites impose the contact conditions. For electric displacement, the series sum of half-cell dielectric resistances sets the face coefficient. For the carrier fluxes, the solver integrates the inverse drift conductance on each half-cell, with a locally linear potential and piecewise constant material coefficients. Joining the two integrals enforces continuous quasi-Fermi energies and common carrier flux across the face. In a uniform material this gives Scharfetter–Gummel fluxes. The code uses `expm1` and its small-argument expansion to preserve small potential and quasi-Fermi differences. A band offset changes the transport conductance through the local carrier densities. Thermionic-emission and tunneling boundary laws would require separate interface models. [Gaury et al., *Sesame*, model and numerical appendix](https://pmc.ncbi.nlm.nih.gov/articles/PMC7047709/)

The contact potential follows local charge neutrality or a specified metal work function. Carrier boundary conditions independently support a fixed reservoir quasi-Fermi level or a finite surface exchange velocity. A zero surface velocity imposes zero carrier flux. A state supplies the external pair `J = −(Jn + Jp) + Gsh Vint`, `Vterminal = Vint + Rs J`. The shunt spans the internal junction.

## Recombination and charge

Neutral SRH levels add `(np − ni²) / [τp(n + n1) + τn(p + p1)]`. A trap offset above the intrinsic level gives `n1 = ni exp(offset/VT)` and `p1 = ni exp(−offset/VT)`. The radiative and Auger terms add `(np − ni²)(B + Cn n + Cp p)`. The implementation evaluates excess carrier product from the quasi-Fermi splitting to avoid cancellation in equilibrium. Optional interface speeds approximate a neutral midgap SRH sheet using the cell immediately to the right of the boundary. This approximation needs local mesh checks and carries no interface charge.

For a single charged level, steady occupancy is `f = (n/τn + p1/τp) / D`, with `D = (n+n1)/τn + (p+p1)/τp`. A donor contributes `Nt(1−f)` to positive charge density in elementary-charge units. An acceptor contributes `−Nt f`. Occupancy enters both the equilibrium contact neutrality solve and the interior Poisson equation.

## Iteration, mesh and small signals

Equilibrium starts from the local neutral solution, followed by a tridiagonal nonlinear Poisson solve at common Fermi level. The coupled DC solver constructs the three-block nearest-neighbour Jacobian using nine complex-step column groups. It equilibrates residual rows, solves the sparse system, bounds the global Newton step and uses residual backtracking. Illumination starts with a geometric ramp. Bias continuation limits successive voltage increments. A Gummel option performs successive nonlinear block updates in potential and the two quasi-Fermi levels. Singular systems, stalled line searches and exceeded iteration limits raise explicit convergence errors.

Uniform or contact- and interface-clustered meshes use layer-aligned faces. Users can specify all faces explicitly. Global doubling compares terminal current against absolute and relative tolerances. The local adaptive option uses a curvature estimate proportional to cell width squared to flag cells for bisection. A small current error alone cannot establish convergence of local charge or band profiles.

AC analysis uses the converged DC Jacobian plus the free-carrier storage matrix multiplied by `iω`. For a charged level the perturbation of occupancy relaxes by `1/(1+iωNt/D)` relative to the quasistatic perturbation. The corresponding local changes enter the charge and distinct electron and hole capture currents. The terminal current includes displacement current. The solver applies the series resistance to the complex admittance. It reports parallel capacitance `Im(Y)/(2πf)` per area. EQE uses the DC Jacobian with the incremental optical generation vector at constant terminal voltage.

## Numerical scope

The code directly implements the equations above. The SCAPS and NIST benchmarks exercise a specified subset of their parameter space. Temperature changes thermal voltage, equilibrium carrier densities and trap statistics. Users must supply measured temperature dependence of band gaps, mobilities, lifetimes and optical constants. Inputs at extreme densities or high fields can violate the assumed transport regime even if iteration converges. [SCAPS features and original model references](https://scaps.elis.ugent.be/) · [Measured benchmark results](VALIDATION.md)
