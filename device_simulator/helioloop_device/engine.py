"""Cell-centred finite volumes, thermal-voltage variables and sparse Newton solves."""

from dataclasses import dataclass
import warnings
import numpy as np
from scipy.constants import elementary_charge as Q, epsilon_0, Boltzmann, h, c
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve, MatrixRankWarning

EPS = epsilon_0 / 100  # F/cm
HC = h * c * 1e9  # J nm


class ConvergenceError(RuntimeError):
    pass


def exprel(z):
    """expm1(z)/z with a removable singularity, including complex perturbations."""
    small = abs(z) < 1e-4
    out = np.empty_like(z)
    s = z[small]
    out[small] = 1 + s * (0.5 + s * (1 / 6 + s / 24))
    out[~small] = np.expm1(z[~small]) / z[~small]
    return out


@dataclass
class State:
    internal_v: float
    light: float
    variables: np.ndarray
    iterations: int
    owner: object


class Device:
    def __init__(self, project):
        self.project = project
        self._identity = object()
        self.vt = Boltzmann * project.temperature / Q
        self.reference = project.layers[0].chi + project.layers[0].eg / 2
        cells, owners, dop = [], [], []
        for i, layer in enumerate(project.layers):
            t = np.linspace(-1, 1, project.cells_per_layer + 1)
            k = project.mesh_grading
            f = (1 + (np.tanh(k * t) / np.tanh(k) if k else t)) / 2
            if project.mesh_fractions:
                f = np.asarray(project.mesh_fractions[i])
            cells.extend(np.diff(f) * layer.width_um * 1e-4)
            owners.extend([i] * (len(f) - 1))
            end = layer.doping if layer.doping_end is None else layer.doping_end
            dop.extend(layer.doping + (end - layer.doping) * (f[1:] + f[:-1]) / 2)
        self.width = np.r_[0.0, cells, 0.0]
        self.owner = np.r_[owners[0], owners, owners[-1]]
        self.doping = np.r_[project.layers[0].doping, dop, end]
        self.x = np.cumsum(self.width) - self.width / 2
        self.dx = np.diff(self.x)
        self.count = len(self.x)
        for key in (
            "eg",
            "chi",
            "eps",
            "nc",
            "nv",
            "mu_n",
            "mu_p",
            "radiative",
            "auger_n",
            "auger_p",
        ):
            setattr(
                self,
                key,
                np.array([getattr(l, key) for l in project.layers])[self.owner],
            )
        # Relative permittivity is piecewise constant within each half-cell.
        dl, dr = self.width[:-1] / 2, self.width[1:] / 2
        resistance = dl / self.eps[:-1] + dr / self.eps[1:]
        self.dleft = (dl / self.eps[:-1]) / resistance
        self.flux_factor = EPS * self.vt / resistance
        self.rn_l = dl / self.mu_n[:-1]
        self.rn_r = dr / self.mu_n[1:]
        self.rp_l = dl / self.mu_p[:-1]
        self.rp_r = dr / self.mu_p[1:]
        self.ln0 = np.log(self.nc) + (self.chi - self.reference) / self.vt
        self.lp0 = np.log(self.nv) + (self.reference - self.chi - self.eg) / self.vt
        self.ni = np.exp((self.ln0 + self.lp0) / 2)
        self.neutral = (self.lp0 - self.ln0) / 2 + np.arcsinh(
            self.doping / (2 * self.ni)
        )
        self.traps = [
            (self.owner == i, t) for i, l in enumerate(project.layers) for t in l.traps
        ]
        self.charged = [(mask, t) for mask, t in self.traps if t.density]
        if self.charged:
            for _ in range(160):
                n, p = np.exp(self.ln0 + self.neutral), np.exp(self.lp0 - self.neutral)
                trap_charge, derivative = self.trap_charge(n, p, equilibrium=True)
                delta = (p - n + self.doping + trap_charge) / (n + p - derivative)
                self.neutral += np.clip(delta, -2.0, 2.0)
                if np.max(abs(delta)) < 1e-11:
                    break
            else:
                raise ConvergenceError("Contact neutrality solve failed")
        for side, work_function in (
            (0, project.left_work_function),
            (-1, project.right_work_function),
        ):
            if work_function is not None:
                self.neutral[side] = (self.reference - work_function) / self.vt
        self.sheet = np.zeros(self.count)
        faces = np.flatnonzero(np.diff(self.owner))
        if project.interface_traps:
            self.faces = faces
            self.capture = np.array([
                [t.sn_left, t.sn_right, t.sp_left, t.sp_right, t.above_ev]
                for t in project.interface_traps
            ]).T
            snl, snr, spl, spr, level = self.capture
            ev = -self.chi - self.eg
            et = np.maximum(ev[faces], ev[faces + 1]) + level
            self.emission = sum(
                sn * self.nc[j] * np.exp((et + self.chi[j]) / self.vt)
                + sp * self.nv[j] * np.exp((ev[j] - et) / self.vt)
                for j, sn, sp in ((faces, snl, spl), (faces + 1, snr, spr))
            )
        elif project.interface_s:
            self.sheet[faces + 1] = project.interface_s / self.width[faces + 1]
        self.generation, self.incident = self.optics(project.spectrum)
        if project.generation_profile:
            depth, generation = np.asarray(project.generation_profile).T
            faces = np.r_[0.0, np.cumsum(self.width[1:-1]) * 1e4]
            knots = np.union1d(faces, depth)
            values = np.interp(knots, depth, generation)
            cumulative = np.r_[
                0.0, np.cumsum(np.diff(knots) * (values[1:] + values[:-1]) / 2)
            ]
            self.generation[1:-1] = np.diff(
                np.interp(faces, knots, cumulative)
            ) / np.diff(faces)
            self.incident = project.profile_incident_power or 0.0
        self._jac_indices = []
        n = self.count * 3
        for color in range(9):
            columns = np.arange(color, n, 9)
            cc = np.repeat(columns, 9)
            rr = np.repeat((columns // 3 - 1) * 3, 9) + np.tile(
                np.arange(9), len(columns)
            )
            keep = (rr >= 0) & (rr < n)
            self._jac_indices.append((columns, rr[keep], cc[keep]))

    def optics(self, spectrum):
        """Exact Beer–Lambert photon loss per control volume; tabulated alpha in cm^-1."""
        gen = np.zeros(self.count)
        power = 0.0
        for wavelength, flux in spectrum:
            power += HC / wavelength * flux
            alpha = []
            for layer in self.project.layers:
                if layer.absorption_table:
                    wl, a = np.asarray(layer.absorption_table).T
                    coeff = np.interp(wavelength, wl, a, left=0.0, right=0.0)
                else:
                    coeff = layer.alpha if HC / (Q * wavelength) >= layer.eg else 0.0
                alpha.append(coeff)
            depth = np.asarray(alpha)[self.owner[1:-1]] * self.width[1:-1]
            incoming = flux * np.exp(-np.r_[0.0, np.cumsum(depth[:-1])])
            gen[1:-1] += incoming * (-np.expm1(-depth)) / self.width[1:-1]
        return gen, power

    def trap_charge(self, n, p, equilibrium=False):
        charge = np.zeros_like(n)
        derivative = np.zeros_like(n) if equilibrium else None
        for mask, t in self.charged:
            a = self.ni[mask] * np.exp(t.offset_ev / self.vt)
            b = self.ni[mask] * np.exp(-t.offset_ev / self.vt)
            den = (n[mask] + a) / t.tau_n + (p[mask] + b) / t.tau_p
            occupied = (n[mask] / t.tau_n + b / t.tau_p) / den
            charge[mask] += t.density * (float(t.charge == "donor") - occupied)
            if equilibrium:
                derivative[mask] -= t.density * occupied * (1 - occupied)
        return charge, derivative

    def fields(self, y):
        u, fn, fp = y.reshape(-1, 3).T
        n = np.exp(self.ln0 + u + fn)
        p = np.exp(self.lp0 - u - fp)
        # Integrate inverse drift conductance separately in the two half cells.
        du = np.diff(u)
        a = du * self.dleft
        b = du * (1 - self.dleft)
        df, dh = np.diff(fn), np.diff(fp)
        rn = (
            self.rn_l * exprel(-a) / n[:-1] + self.rn_r * exprel(b) * np.exp(df) / n[1:]
        )
        rp = (
            self.rp_l * exprel(a) / p[:-1]
            + self.rp_r * exprel(-b) * np.exp(-dh) / p[1:]
        )
        jn = Q * self.vt * np.expm1(df) / rn
        jp = -Q * self.vt * np.expm1(-dh) / rp
        excess = self.ni**2 * np.expm1(fn - fp)
        rate = (
            self.radiative
            + self.auger_n * n
            + self.auger_p * p
            + self.sheet / (n + p + 2 * self.ni)
        )
        for mask, trap in self.traps:
            shift = np.exp(trap.offset_ev / self.vt)
            rate[mask] += 1 / (
                trap.tau_p * (n[mask] + self.ni[mask] * shift)
                + trap.tau_n * (p[mask] + self.ni[mask] / shift)
            )
        rec = excess * rate
        if self.project.interface_traps:
            # Interpolate the carrier activities at the common face using the
            # same half-cell drift resistances as the transport flux above.
            i = self.faces
            r = i + 1
            wn = self.rn_l[i] * exprel(-a[i]) / n[i] / rn[i]
            wp = self.rp_l[i] * exprel(a[i]) / p[i] / rp[i]
            fn_face = fn[i] + np.log1p(wn * np.expm1(df[i]))
            fp_face = fp[i] - np.log1p(wp * np.expm1(-dh[i]))
            snl, snr, spl, spr, _ = self.capture
            electrons = (
                snl * n[i] * np.exp(a[i] + fn_face - fn[i])
                + snr * n[r] * np.exp(-b[i] + fn_face - fn[r])
            )
            holes = (
                spl * p[i] * np.exp(-a[i] + fp[i] - fp_face)
                + spr * p[r] * np.exp(b[i] + fp[r] - fp_face)
            )
            # Shared trap occupancy. Use expm1 for exact equilibrium balance.
            sheet = electrons * holes * -np.expm1(fp_face - fn_face) / (
                electrons + holes + self.emission
            )
            # Split the sink by electron resistance. The face correction gives
            # holes their own split (1-wp, wp) without losing a pair or charge.
            rec[i] += (1 - wn) * sheet / self.width[i]
            rec[r] += wn * sheet / self.width[r]
            jp[i] += Q * (wn - wp) * sheet
        return n, p, jn, jp, rec

    def residual(self, y, v, gen):
        u, fn, fp = y.reshape(-1, 3).T
        n, p, jn, jp, rec = self.fields(y)
        source = Q * self.width * (rec - gen)
        charge = p - n + self.doping
        if self.charged:
            charge += self.trap_charge(n, p)[0]
        out = np.empty((self.count, 3), dtype=y.dtype)
        out[1:-1, 0] = (
            np.diff(self.flux_factor * np.diff(u)) + Q * self.width[1:-1] * charge[1:-1]
        )
        out[1:-1, 1] = np.diff(jn) - source[1:-1]
        out[1:-1, 2] = np.diff(jp) + source[1:-1]
        out[0] = (u[0] - self.neutral[0], fn[0], fp[0])
        bias = v / self.vt
        out[-1] = (u[-1] - self.neutral[-1] - bias, fn[-1] + bias, fp[-1] + bias)
        for side, speeds in (
            (0, self.project.left_contact),
            (-1, self.project.right_contact),
        ):
            edge_sign = 1 if side == 0 else -1
            if speeds[0] is not None:
                neq = np.exp(self.ln0[side] + self.neutral[side])
                out[side, 1] = jn[side] - edge_sign * Q * speeds[0] * neq * np.expm1(
                    u[side] - self.neutral[side] + fn[side]
                )
            if speeds[1] is not None:
                peq = np.exp(self.lp0[side] - self.neutral[side])
                out[side, 2] = jp[side] + edge_sign * Q * speeds[1] * peq * np.expm1(
                    self.neutral[side] - u[side] - fp[side]
                )
        return out.ravel()

    def jacobian(self, y, v, gen):
        values, rows, cols = [], [], []
        for columns, rr, cc in self._jac_indices:
            perturbed = y.astype(complex)
            perturbed[columns] += 1e-25j
            deriv = self.residual(perturbed, v, gen).imag / 1e-25
            values.append(deriv[rr])
            rows.append(rr)
            cols.append(cc)
        return coo_matrix(
            (np.concatenate(values), (np.concatenate(rows), np.concatenate(cols))),
            shape=(len(y), len(y)),
        ).tocsc()

    def _gummel(self, v, gen, initial):
        """Nonlinear block Gauss–Seidel in potential and the two quasi-Fermi levels."""
        y = initial.copy()
        for iteration in range(self.project.max_iterations):
            change = 0.0
            for field in range(3):
                idx = np.arange(field, len(y), 3)
                jac = self.jacobian(y, v, gen)[idx, :][:, idx]
                residual = self.residual(y, v, gen)[idx]
                scale = np.asarray(abs(jac).sum(axis=1)).ravel()
                with warnings.catch_warnings():
                    warnings.simplefilter("error", MatrixRankWarning)
                    try:
                        delta = spsolve(diags(1 / scale) @ jac, -residual / scale)
                    except (MatrixRankWarning, RuntimeError) as exc:
                        raise ConvergenceError("Gummel block singular") from exc
                largest = np.max(abs(delta))
                if not np.isfinite(largest):
                    raise ConvergenceError("Nonfinite Gummel update")
                change = max(change, largest)
                y[idx] += delta * min(1.0, 2.0 / max(largest, 1e-30))
            if change < self.project.tolerance:
                return y, iteration + 1
        raise ConvergenceError(f"Gummel iteration limit at {v:g} V")

    def _solve(self, v, gen, initial):
        if self.project.method == "gummel":
            return self._gummel(v, gen, initial)
        y = initial.copy()
        for step in range(self.project.max_iterations):
            with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                f = self.residual(y, v, gen)
                jac = self.jacobian(y, v, gen)
            scale = np.asarray(abs(jac).sum(axis=1)).ravel()
            if not np.all(np.isfinite(scale)) or np.min(scale) <= 0:
                raise ConvergenceError(f"Singular or nonfinite Jacobian at {v:g} V")
            with warnings.catch_warnings():
                warnings.simplefilter("error", MatrixRankWarning)
                try:
                    delta = spsolve(diags(1 / scale) @ jac, -f / scale)
                except (MatrixRankWarning, RuntimeError) as e:
                    raise ConvergenceError(f"Linear solve failed at {v:g} V") from e
            size = np.max(abs(delta))
            if not np.isfinite(size):
                raise ConvergenceError(f"Nonfinite Newton step at {v:g} V")
            if (
                size < self.project.tolerance
                and np.max(abs(f / scale)) < self.project.tolerance
            ):
                return y, step
            # Large quasi-Fermi corrections occur when illuminating a dark minority
            # population. Bound individual field updates, then test a new residual.
            direction = delta * min(1.0, 3.0 / max(size, 1e-30))
            norm = np.linalg.norm(f / scale)
            for factor in 0.5 ** np.arange(14):
                candidate = y + factor * direction
                with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                    score = np.linalg.norm(self.residual(candidate, v, gen) / scale)
                if score < norm:
                    y = candidate
                    break
            else:
                raise ConvergenceError(
                    f"Newton line search stalled at {v:g} V (step {step})"
                )
        raise ConvergenceError(f"Newton iteration limit at {v:g} V")

    def equilibrium(self):
        y = np.zeros((self.count, 3))
        y[:, 0] = self.neutral
        u = y[:, 0]
        from scipy.sparse import diags as bands

        for _ in range(150):
            n, p = np.exp(self.ln0 + u), np.exp(self.lp0 - u)
            charge, dcharge = self.trap_charge(n, p, equilibrium=True)
            f = (
                np.diff(self.flux_factor * np.diff(u))
                + Q * self.width[1:-1] * (p - n + self.doping + charge)[1:-1]
            )
            main = -(
                self.flux_factor[1:]
                + self.flux_factor[:-1]
                + Q * self.width[1:-1] * (n + p - dcharge)[1:-1]
            )
            off = self.flux_factor[1:-1]
            du = spsolve(bands([off, main, off], [-1, 0, 1], format="csc"), -f)
            u[1:-1] += np.clip(du, -2.0, 2.0)
            if np.max(abs(du)) < 1e-10:
                return State(0.0, 0.0, y.ravel(), _ + 1, self._identity)
        raise ConvergenceError("Equilibrium Poisson iteration limit")

    def solve(self, voltage=0.0, light=1.0, previous=None):
        if not np.isfinite(voltage) or not np.isfinite(light) or light < 0:
            raise ValueError(
                "Bias and light scale must be finite; light must be nonnegative"
            )
        state = previous if previous is not None else self.equilibrium()
        if state.owner is not self._identity or state.variables.shape != (
            3 * self.count,
        ):
            raise ValueError("Incompatible initial state")
        steps = 0
        # Increase optical power geometrically to populate dark minority bands.
        if state.light != light:
            powers = [light]
            if state.light < light and np.any(self.generation):
                powers = list(np.geomspace(max(light * 1e-12, state.light), light, 10))
            for power in powers:
                y, it = self._solve(
                    state.internal_v, power * self.generation, state.variables
                )
                steps += it
                state = State(state.internal_v, power, y, steps, self._identity)
        dv = voltage - state.internal_v
        if dv:
            count = max(1, int(np.ceil(abs(dv) / 0.06)))
            for v in np.linspace(state.internal_v, voltage, count + 1)[1:]:
                y, it = self._solve(v, light * self.generation, state.variables)
                steps += it
                state = State(float(v), light, y, steps, self._identity)
        return state

    def currents(self, state):
        if state.owner is not self._identity:
            raise ValueError("State belongs to another device")
        _, _, jn, jp, _ = self.fields(state.variables)
        return -(jn + jp) + self.project.shunt_conductance * state.internal_v

    def terminal(self, state):
        current = float(np.mean(self.currents(state)))
        return state.internal_v + self.project.series * current, current

    def profile(self, state):
        if state.owner is not self._identity:
            raise ValueError("State belongs to another device")
        y = state.variables
        u, fn, fp = y.reshape(-1, 3).T
        n, p, jn, jp, rec = self.fields(y)
        ec = self.reference - self.chi - self.vt * u
        return (
            dict(
                x_um=self.x * 1e4,
                potential_V=u * self.vt,
                Ec_eV=ec,
                Ev_eV=ec - self.eg,
                Efn_eV=fn * self.vt,
                Efp_eV=fp * self.vt,
                n_cm3=n,
                p_cm3=p,
                generation_cm3_s=self.generation * state.light,
                recombination_cm3_s=rec,
            ),
            dict(
                x_um=(self.x[1:] + self.x[:-1]) * 5e3,
                field_V_cm=-self.vt * np.diff(u) / self.dx,
                Jn_A_cm2=jn,
                Jp_A_cm2=jp,
            ),
        )
