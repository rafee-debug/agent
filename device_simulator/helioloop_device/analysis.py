"""Terminal measurements. Positive current enters the device at the right contact."""

from dataclasses import replace
from pathlib import Path
import numpy as np
from scipy.optimize import minimize_scalar
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve
from .engine import Device, Q


def sweep(device, biases, light=1.0, initial=None):
    """Sweep INTERNAL right-contact biases. Returns external voltage, J, and states."""
    points, states = [], []
    previous = initial
    for voltage in biases:
        previous = device.solve(float(voltage), light, previous)
        points.append(device.terminal(previous))
        states.append(previous)
    if not points:
        raise ValueError("Supply at least one bias")
    return np.array(points), states


def metrics(curve, incident):
    """Piecewise-linear IV interpolation, exact maximum of each quadratic V*(-J)."""
    v, j = np.asarray(curve).T
    if not np.all(np.isfinite(curve)) or len(v) < 2:
        raise ValueError("Operating points require a finite curve")
    order = np.argsort(v)
    v, j = v[order], j[order]
    if np.any(np.diff(v) <= 0) or not v[0] <= 0 <= v[-1]:
        raise ValueError("Distinct voltages must bracket short circuit")
    jsc = -np.interp(0.0, v, j)
    if jsc <= 0:
        raise ValueError("No positive delivered current at short circuit")
    hits = np.flatnonzero((j[:-1] <= 0) & (j[1:] >= 0) & (v[1:] > 0) & (j[1:] > j[:-1]))
    if not len(hits):
        raise ValueError("Increase sweep range to bracket open circuit")
    k = hits[0]
    voc = v[k] - j[k] * (v[k + 1] - v[k]) / (j[k + 1] - j[k])
    knots = np.r_[0.0, v[(v > 0) & (v < voc)], voc]
    currents = np.interp(knots, v, j)
    slopes = np.diff(currents) / np.diff(knots)
    intercepts = currents[:-1] - slopes * knots[:-1]
    peaks = np.divide(-intercepts, 2 * slopes, out=knots[:-1].copy(), where=slopes != 0)
    candidates = np.r_[knots, np.clip(peaks, knots[:-1], knots[1:])]
    power = -candidates * np.interp(candidates, v, j)
    best = int(np.argmax(power))
    return dict(
        Jsc_A_cm2=float(jsc),
        Voc_V=float(voc),
        Vmp_V=float(candidates[best]),
        Jmp_delivered_A_cm2=float(-np.interp(candidates[best], v, j)),
        Pmp_W_cm2=float(power[best]),
        FF=float(power[best] / (voc * jsc)),
        PCE_percent=float(100 * power[best] / incident) if incident > 0 else None,
    )


class LinearResponse:
    """Linearize free carriers and single-level charged-trap occupancy at DC."""

    def __init__(self, device, state):
        if state.owner is not device._identity:
            raise ValueError("State belongs to another device")
        self.device, self.state = device, state
        y = state.variables
        self.jac = device.jacobian(y, state.internal_v, device.generation * state.light)
        n, p, *_ = device.fields(y)
        i = np.arange(1, device.count - 1) * 3
        zn = -Q * device.width[1:-1] * n[1:-1]
        zp = -Q * device.width[1:-1] * p[1:-1]
        self.mass = coo_matrix(
            (
                np.r_[zn, zn, zp, zp],
                (np.r_[i + 1, i + 1, i + 2, i + 2], np.r_[i, i + 1, i, i + 2]),
            ),
            shape=self.jac.shape,
        ).tocsc()
        self.trap_modes = []
        for mask, trap in device.charged:
            sites = np.flatnonzero(mask & (device.width > 0))
            n1 = device.ni[sites] * np.exp(trap.offset_ev / device.vt)
            p1 = device.ni[sites] * np.exp(-trap.offset_ev / device.vt)
            electrons = (n[sites] + n1) / trap.tau_n
            holes = (p[sites] + p1) / trap.tau_p
            den = electrons + holes
            occ = (n[sites] / trap.tau_n + p1 / trap.tau_p) / den
            dn = n[sites] * (1 - occ) / (trap.tau_n * den)
            dp = p[sites] * occ / (trap.tau_p * den)
            df = np.column_stack([dn + dp, dn, dp])
            slopes = np.column_stack(
                [-np.full(len(sites), trap.density), electrons, holes]
            )
            values = (
                (Q * device.width[sites, None, None])
                * slopes[:, :, None]
                * df[:, None, :]
            )
            base = 3 * sites[:, None] + np.arange(3)
            self.trap_modes.append(
                (
                    den / trap.density,
                    values,
                    np.repeat(base, 3, axis=1).ravel(),
                    np.tile(base, (1, 3)).ravel(),
                )
            )
        self.drive = np.zeros_like(y)
        self.drive[-3:] = (
            np.array(
                [
                    1.0,
                    -float(device.project.right_contact[0] is None),
                    -float(device.project.right_contact[1] is None),
                ]
            )
            / device.vt
        )
        self.terminal_gradient = np.zeros(6)
        for idx in range(-6, 0):
            perturbed = y.astype(complex)
            perturbed[idx] += 1e-25j
            _, _, jn, jp, _ = device.fields(perturbed)
            self.terminal_gradient[idx + 6] = -(jn[-1] + jp[-1]).imag / 1e-25

    def _response(self, omega, rhs):
        a = self.jac + 1j * omega * self.mass if omega else self.jac
        if omega:
            for rate, values, rr, cc in self.trap_modes:
                lag = -1j * omega / (rate + 1j * omega)
                correction = (values * lag[:, None, None]).ravel()
                a = a + coo_matrix((correction, (rr, cc)), shape=a.shape).tocsc()
        scale = 1 / np.asarray(abs(a).sum(axis=1)).ravel()
        dy = spsolve(diags(scale) @ a, rhs * scale)
        current = self.terminal_gradient @ dy[-6:]
        return current + 1j * omega * self.device.flux_factor[-1] * (dy[-3] - dy[-6])

    def admittance(self, frequency):
        """Terminal Y in S/cmÃ‚Â². C=Im(Y)/(2*pi*f), includes displacement current."""
        if not np.isfinite(frequency) or frequency < 0:
            raise ValueError("Frequency must be finite and nonnegative")
        internal = (
            self._response(2 * np.pi * frequency, self.drive)
            + self.device.project.shunt_conductance
        )
        return internal / (1 + self.device.project.series * internal)

    def eqe(self, wavelengths):
        """Differential collected electrons per incident photon at fixed external bias."""
        d = self.device
        slope = self._response(0.0, self.drive).real + d.project.shunt_conductance
        out = []
        for wl in wavelengths:
            if not np.isfinite(wl) or wl <= 0:
                raise ValueError("Wavelength must be finite and positive")
            gen, _ = d.optics(((wl, 1e15),))
            rhs = np.zeros_like(self.drive).reshape(-1, 3)
            rhs[:, 1] = -Q * d.width * gen
            rhs[:, 2] = -rhs[:, 1]
            out.append(
                -self._response(0.0, rhs.ravel()).real
                / (Q * 1e15 * (1 + d.project.series * slope))
            )
        return np.array(out)


def with_parameter(project, layer, parameter, value):
    allowed = {
        "width_um",
        "doping",
        "eg",
        "chi",
        "eps",
        "nc",
        "nv",
        "mu_n",
        "mu_p",
        "alpha",
        "radiative",
        "auger_n",
        "auger_p",
    }
    if layer is None:
        if parameter not in ("series", "shunt_conductance", "temperature"):
            raise ValueError("Unknown project parameter")
        return replace(project, **{parameter: float(value)})
    if parameter not in allowed or not 0 <= layer < len(project.layers):
        raise ValueError("Invalid layer or parameter")
    layers = list(project.layers)
    layers[layer] = replace(layers[layer], **{parameter: float(value)})
    return replace(project, layers=tuple(layers))


def batch(project, biases, layer, parameter, values):
    biases = tuple(biases)
    for val in values:
        d = Device(with_parameter(project, layer, parameter, val))
        curve, _ = sweep(d, biases)
        yield val, metrics(curve, d.incident)


def optimize(project, biases, layer, parameter, bounds, tolerance):
    """Bounded scalar Pmp optimization. The caller chooses a physically meaningful interval."""
    if tolerance <= 0 or bounds[0] >= bounds[1]:
        raise ValueError("Supply increasing bounds and a positive absolute tolerance")
    biases = tuple(biases)

    def objective(x):
        return -next(batch(project, biases, layer, parameter, [x]))[1]["Pmp_W_cm2"]

    result = minimize_scalar(
        objective, bounds=bounds, method="bounded", options={"xatol": tolerance}
    )
    if not result.success:
        raise RuntimeError(result.message)
    trials = [(float(result.x), float(result.fun))] + [
        (x, objective(x)) for x in bounds
    ]
    x, loss = min(trials, key=lambda pair: pair[1])
    return {"value": x, "Pmp_W_cm2": -loss}


def sensitivity(project, biases, layer, parameter, center, step):
    if step <= 0:
        raise ValueError("Positive finite-difference step required")
    rows = list(
        batch(project, biases, layer, parameter, [center - step, center + step])
    )
    return {
        key: (rows[1][1][key] - rows[0][1][key]) / (2 * step)
        for key in rows[0][1]
        if rows[0][1][key] is not None and rows[1][1][key] is not None
    }


def refine(project, voltage, light=1.0, rtol=1e-3, atol=1e-9, levels=4):
    """Global refinement with an explicit terminal-current convergence criterion."""
    history = []
    for _ in range(levels):
        d = Device(project)
        state = d.solve(voltage, light)
        current = d.terminal(state)[1]
        history.append((project.cells_per_layer, current))
        if len(history) > 1 and abs(current - history[-2][1]) <= atol + rtol * abs(
            current
        ):
            return d, state, history
        if project.mesh_fractions:
            faces = tuple(
                tuple(np.sort(np.r_[z, (np.array(z[1:]) + z[:-1]) / 2]))
                for z in project.mesh_fractions
            )
            project = replace(project, mesh_fractions=faces)
        else:
            project = replace(project, cells_per_layer=project.cells_per_layer * 2)
    raise RuntimeError(f"Mesh tolerance unmet: {history}")


def adapt(device, state, threshold=0.05):
    """Bisect cells where the estimated quadratic field interpolation error exceeds threshold (kT)."""
    if not np.isfinite(threshold) or threshold <= 0:
        raise ValueError("Positive adaptive threshold required")
    if state.owner is not device._identity:
        raise ValueError("State belongs to another device")
    slopes = np.diff(state.variables.reshape(-1, 3), axis=0) / device.dx[:, None]
    curvature = 2 * np.diff(slopes, axis=0) / (device.dx[1:] + device.dx[:-1])[:, None]
    indicator = np.max(abs(curvature), axis=1) * device.width[1:-1] ** 2 / 8
    faces = []
    for i, layer in enumerate(device.project.layers):
        mask = device.owner[1:-1] == i
        edges = np.r_[
            0.0, np.cumsum(device.width[1:-1][mask]) / (layer.width_um * 1e-4)
        ]
        edges[-1] = 1.0
        centers = (edges[1:] + edges[:-1]) / 2
        faces.append(tuple(np.sort(np.r_[edges, centers[indicator[mask] > threshold]])))
    return Device(replace(device.project, mesh_fractions=tuple(faces)))


def save_table(path, columns):
    np.savetxt(
        Path(path),
        np.column_stack(list(columns.values())),
        delimiter=",",
        header=",".join(columns),
        comments="",
        fmt="%.12g",
    )
