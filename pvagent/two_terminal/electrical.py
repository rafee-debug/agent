"""Subcell equivalent circuit, current-continuous series connection and numeric critic."""
import numpy as np
from scipy.constants import Boltzmann, elementary_charge
from scipy.optimize import least_squares

from ..physics import operating_points, write_curve
from .reference import REF, numeric_pairs


def solcore_subcell(cell, jph, protocol, folder):
    from solcore.solar_cell import SolarCell
    from solcore.solar_cell_solver import solar_cell_solver
    from solcore.structure import Junction

    # Stage 4 is the standalone calibration set. Stage 6 and 7 are test data.
    v, j = numeric_pairs(REF / f"JV_{cell.title()}_subcell.txt").T
    rs = {"top": 1.5e-5, "bottom": 1e-5}[cell]
    u = v + j*10*rs
    vt = Boltzmann*protocol["temperature_K"]/elementary_charge

    def residual(p):
        j01, j02 = np.exp(p[:2])
        return p[4] - j01*np.expm1(u/vt) - j02*np.expm1(u/(p[2]*vt)) - p[3]*u - 10*j

    fit = least_squares(residual, [-40, -18, 2, 1, max(j)*10],
                        bounds=([-85, -85, 1.05, 1e-5, 0], [0, 3, 5, 500, 800]),
                        x_scale="jac", max_nfev=5000)
    if not fit.success:
        raise ValueError(f"Standalone calibration failed for {cell}")
    a, b, n, conductance, standalone_jph = fit.x
    params = dict(j01=float(np.exp(a)), j02=float(np.exp(b)), n1=1., n2=float(n),
                  R_shunt=float(1/conductance), jsc=float(jph*10))
    device = SolarCell([Junction(kind="2D", **params)], T=protocol["temperature_K"], R_series=rs)
    upper = 1.28 if cell == "top" else 0.78
    solar_cell_solver(device, "iv", user_options={"optics_method": None, "light_iv": True,
                      "mpp": True, "voltages": np.linspace(-1.5, upper, 2781),
                      "internal_voltages": np.linspace(-1.65, upper+0.08, 6001)})
    v, j = device.iv["IV"]
    j = np.asarray(j)/10
    write_curve(folder, v, j)
    return {"metrics": operating_points(v, j), "calibration": params,
            "standalone_jph_A_m2": float(standalone_jph), "fit_rmse_mA_cm2": float(np.sqrt(np.mean(fit.fun**2))/10),
            "Rs_ohm_m2": rs}


def inverse(curve):
    v, j = np.asarray(curve).T
    if not np.isfinite(curve).all() or not np.all(np.diff(v) > 0):
        raise ValueError("Expected finite, voltage-ordered subcell data")
    if np.any(np.diff(j) > 1e-7):
        raise ValueError("Nonmonotonic J-V branch cannot be inverted unambiguously")
    current, idx = np.unique(j[::-1], return_index=True)
    return current, v[::-1][idx]


def series(top, bottom):
    # Parameterize by limiting-cell voltage. Its reverse current can be nearly
    # flat or weakly nonmonotone. Inverting that branch would amplify noise.
    for a in (top, bottom):
        if not np.isfinite(a).all() or not np.all(np.diff(a[:,0]) > 0):
            raise ValueError("Expected finite, voltage-ordered subcell data")
    limiting, partner = sorted((top, bottom), key=lambda a: np.interp(0,*a.T))
    partner_j, partner_v = inverse(partner)
    v_l, j_l = limiting.T
    points = np.unique(np.r_[v_l, np.linspace(v_l[0],v_l[-1],10001)])
    j = np.interp(points, v_l, j_l)
    shared = (j >= partner_j[0]) & (j <= partner_j[-1])
    j = j[shared]
    v = points[shared] + np.interp(j,partner_j,partner_v)
    if len(v) < 10 or np.any(np.diff(v) <= 0) or v[0] > 0 or v[-1] <= 0 or j[-1] > 0:
        raise ValueError("Common-current curves do not bracket terminal short and open circuit")
    return np.c_[v,j]


def reference_subcells():
    data = np.genfromtxt(REF/"JV_Top_and_ bottom_subcell.csv", delimiter=",",
                         skip_header=3, usecols=(1, 2, 5, 6))
    pairs = [data[:, :2], data[:, 2:]]
    return {cell: operating_points(*a[np.isfinite(a).all(axis=1)].T)
            for cell, a in zip(("top", "bottom"), pairs)}


def curve_rmse(curve, reference, currents):
    # Test the generating branch only. A reference current outside the
    # simulated supply is a failed coverage check regardless of reverse behavior.
    if max(currents) > max(curve[:,1]):
        return None
    actual, expected = inverse(curve[curve[:,0] >= 0]), inverse(reference)
    if any(min(currents) < j[0] or max(currents) > j[-1] for j, _ in (actual, expected)):
        return None
    return float(np.sqrt(np.mean((np.interp(currents, *actual) - np.interp(currents, *expected))**2)))


def critic(protocol, engines, reference_metrics=None, target=None):
    """Pure. Missing observations, NaNs and out-of-domain curve errors fail closed."""
    checks = {}
    def compare(name, delta, limit):
        valid = delta is not None and np.isfinite(delta)
        checks[name] = {"absolute_error": float(abs(delta)) if valid else None,
                        "limit": float(limit), "passed": bool(valid and abs(delta) <= limit)}
    tol = protocol["absolute_tolerances"]
    for engine in ("solcore", "scaps"):
        result = engines.get(engine, {})
        for cell in ("top", "bottom", "tandem"):
            vals = result.get(cell, {})
            if reference_metrics:
                for metric, limit in tol.items():
                    compare(f"{engine}/{cell}/{metric}", vals.get(metric, np.nan)-reference_metrics[cell][metric], limit)
        compare(engine+"/Jsc_match", result.get("top", {}).get("jsc_mA_cm2", np.nan) -
                result.get("bottom", {}).get("jsc_mA_cm2", np.nan), protocol["maximum_subcell_jsc_difference_mA_cm2"])
        if reference_metrics:
            compare(engine+"/curve_rmse_V", result.get("curve_rmse_V"), protocol["maximum_tandem_voltage_rmse_V"])
        if target is not None:
            value = result.get("tandem", {}).get("pce_pct", np.nan)
            compare(engine+"/efficiency_shortfall_pp", np.maximum(0, target-value), 0)
    for cell in ("top", "bottom", "tandem"):
        for metric, limit in tol.items():
            a, b = [engines.get(e, {}).get(cell, {}).get(metric, np.nan) for e in ("solcore", "scaps")]
            compare(f"agreement/{cell}/{metric}", a-b, limit)
    return {"passed": all(entry["passed"] for entry in checks.values()), "checks": checks}

