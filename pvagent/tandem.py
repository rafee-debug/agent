"""Fixed, published limiting case for teaching spectral splitting and current matching."""
import numpy as np
from scipy.constants import Boltzmann, c, elementary_charge as q, h
from scipy.integrate import quad

from .physics import operating_points, write_curve


def ideal_tandem(folder):
    from solcore.light_source import LightSource
    from solcore.solar_cell import SolarCell
    from solcore.solar_cell_solver import solar_cell_solver
    from solcore.structure import Junction

    top, bottom, temp = 1.73, 1.12, 300.0
    wavelength = np.arange(280.0, 4000.01, 0.25)*1e-9
    energy_eV = h*c/(q*wavelength)
    source = LightSource(source_type="standard", version="AM1.5g", x=wavelength,
                         output_units="photon_flux_per_m")
    _, flux = source.spectrum(x=wavelength, output_units="photon_flux_per_m")
    masks = [energy_eV >= top, (energy_eV >= bottom) & (energy_eV < top)]
    photon_currents = [float(q*np.trapezoid(flux*mask, wavelength)) for mask in masks]
    junctions = []
    for gap, jl in zip([top, bottom], photon_currents):
        # One emitting hemisphere for each ideal junction. Use x = E/kT
        # to integrate the thermal photon flux without numerical underflow.
        xg = gap*q/(Boltzmann*temp)
        integral = quad(lambda x: x*x*np.exp(-x)/(1-np.exp(-x)), xg, xg+100,
                        epsabs=0, epsrel=1e-10)[0]
        j0 = q*2*np.pi*(Boltzmann*temp)**3/(h**3*c**2)*integral
        junctions.append(Junction(kind="2D", n1=1., j01=j0, j02=0., jsc=jl))
    cell = SolarCell(junctions, T=temp)
    solar_cell_solver(cell, "iv", user_options={"optics_method": None, "light_iv": True,
        "mpp": True, "light_source": source, "wavelength": wavelength,
        "internal_voltages": np.linspace(-1.8, 1.8, 24001), "voltages": np.linspace(0, 2.55, 5101)})
    voltage, current = cell.iv["IV"]
    write_curve(folder, voltage, current/10)
    metrics = operating_points(voltage, current/10)
    return {"kind": "Published ideal two-terminal reference only", "temperature_K": temp,
            "gap_eV": [top, bottom], "photocurrents_mA_cm2": [j/10 for j in photon_currents],
            "metrics": metrics, "literature_limit_pct": 45.1,
            "difference_pp": metrics["pce_pct"] - 45.1,
            "source": "https://www.lmpv.nl/wp-content/uploads/2021/02/Chapter7.pdf",
            "assumptions": "One sun. Perfect step absorption, two disjoint photon bands, radiative-only diodes, ideal interconnect, no luminescent coupling. Efficiency normalized to 1000 W/m2."}

