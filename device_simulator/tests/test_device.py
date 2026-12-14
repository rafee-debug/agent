from dataclasses import replace
import numpy as np
import pytest
from helioloop_device import *
from helioloop_device.engine import Q, EPS
from helioloop_device.model import InterfaceTrap
from helioloop_device.analysis import with_parameter


def slab():
    return Project(
        "Homogeneous slab", (Layer("Slab", 1.8, 1e15, traps=()),), cells_per_layer=12
    )


def test_homogeneous_resistor_and_dielectric():
    d = Device(slab())
    state = d.solve(0.03, 0.0)
    n, p, *_ = d.fields(state.variables)
    sigma = Q * (d.mu_n[0] * n[0] + d.mu_p[0] * p[0])
    length = d.x[-1]
    np.testing.assert_allclose(d.currents(state), sigma * 0.03 / length, rtol=1e-9)
    response = LinearResponse(d, state)
    for f in (1e3, 1e5, 1e7):
        actual = response.admittance(f)
        assert actual.real == pytest.approx(sigma / length, rel=1e-8)
        assert actual.imag / (2 * np.pi * f) == pytest.approx(
            EPS * d.eps[0] / length, rel=1e-7
        )


def test_pn_equilibrium_built_in_and_gauss_law():
    d = Device(silicon())
    s = d.equilibrium()
    u = s.variables.reshape(-1, 3)[:, 0]
    n, p, jn, jp, r = d.fields(s.variables)
    np.testing.assert_allclose(n * p, d.ni**2, rtol=1e-12)
    assert np.max(abs(jn) + abs(jp)) == 0 and np.max(abs(r)) == 0
    barrier = d.vt * (u[0] - u[-1])
    assert barrier == pytest.approx(
        d.vt * np.log(d.doping[0] * abs(d.doping[-1]) / d.ni[0] ** 2), abs=1e-8
    )
    flux = d.flux_factor * np.diff(u)
    assert abs(flux[-1] - flux[0] + np.sum(Q * d.width * (d.doping + p - n))) < 1e-15


def test_heterojunction_detailed_balance_and_optics():
    l = Layer("n", 0.2, 1e16)
    p = replace(l, name="p", width_um=0.6, chi=4.19, eg=1.23, doping=-1e16)
    proj = Project("Step", (l, p), interface_s=(100.0,), cells_per_layer=15)
    d = Device(proj)
    s = d.equilibrium()
    _, _, jn, jp, r = d.fields(s.variables)
    assert np.max(abs(jn) + abs(jp)) == 0 and np.max(abs(r)) == 0
    gen, _ = d.optics([(650, 1e16)])
    assert gen @ d.width == pytest.approx(
        1e16 * (1 - np.exp(-l.alpha * d.x[-1])), rel=1e-12
    )
    assert np.max(d.optics([(1500, 1e16)])[0]) == 0
    state = d.solve(0.1)
    assert np.ptp(d.currents(state)) < 1e-7


def test_two_sided_sheet_balance_and_conservation():
    trap = InterfaceTrap(5400, 5400, 300, 3, 0.5)
    base = silicon()
    project = replace(base, interface_traps=(trap,), cells_per_layer=12)
    assert Project.from_dict(project.to_dict()) == project
    device = Device(project)
    equilibrium = device.equilibrium()
    assert np.all(device.fields(equilibrium.variables)[-1] == 0)
    state = device.solve(0.1)
    assert np.ptp(device.currents(state)) < 1e-7
    rec = device.fields(state.variables)[-1]
    bulk = Device(replace(project, interface_traps=())).fields(state.variables)[-1]
    assert (rec - bulk) @ device.width > 0
    # The saved harmonic summary must not add a second sink.
    old = Device(replace(project, interface_s=(1e5,)))
    np.testing.assert_array_equal(rec, old.fields(state.variables)[-1])
    with pytest.raises(ValueError):
        replace(project, interface_traps=(trap, trap))


def test_eqe_matches_optical_derivative_and_dc_conductance():
    d = Device(replace(silicon(), cells_per_layer=20))
    s = d.solve(0.25)
    ac = LinearResponse(d, s)
    ds = 1e-4
    jp = d.terminal(d.solve(0.25, 1 + ds, s))[1]
    jm = d.terminal(d.solve(0.25, 1 - ds, s))[1]
    assert ac.eqe([650])[0] == pytest.approx(
        -(jp - jm) / (2 * ds * Q * d.project.spectrum[0][1]), rel=2e-5
    )
    assert ac.eqe([1400])[0] == 0
    dv = 1e-4
    jp = d.terminal(d.solve(0.25 + dv, 1, s))[1]
    jm = d.terminal(d.solve(0.25 - dv, 1, s))[1]
    assert ac.admittance(0).real == pytest.approx((jp - jm) / (2 * dv), rel=5e-5)


def test_external_resistances_and_metrics():
    p = replace(slab(), series=2.0, shunt_conductance=0.01)
    d = Device(p)
    s = d.solve(0.01, 0)
    v, j = d.terminal(s)
    assert v == pytest.approx(0.01 + 2 * j)
    assert LinearResponse(d, s).admittance(0).real == pytest.approx(j / v, rel=1e-9)
    result = metrics(np.array([[-0.1, -0.044], [0.5, -0.02], [1.0, 0.0]]), 0.1)
    assert result["FF"] == pytest.approx(0.25)
    assert result["PCE_percent"] == pytest.approx(10.0)
    with pytest.raises(ValueError):
        metrics([[0, -1], [0.2, -0.5]], 1)


def test_mesh_and_current_continuity():
    p = replace(silicon(), cells_per_layer=20)
    d, s, history = refine(p, 0.3, rtol=3e-3)
    assert len(history) >= 2 and np.ptp(d.currents(s)) < 2e-8
    n, p, jn, jp, r = d.fields(s.variables)
    assert jn[-1] - jn[0] == pytest.approx(Q * ((r - d.generation) @ d.width), abs=2e-8)
    assert jp[-1] - jp[0] == pytest.approx(
        -Q * ((r - d.generation) @ d.width), abs=2e-8
    )


def test_save_load_and_reject_invalid(tmp_path):
    p = silicon()
    path = tmp_path / "p.json"
    p.save(path)
    assert Project.load(path).to_dict() == p.to_dict()
    with pytest.raises(ValueError):
        replace(p, temperature=float("nan"))
    with pytest.raises(ValueError):
        replace(p, spectrum=((-1.0, 1.0),))
    with pytest.raises(ValueError):
        with_parameter(p, 0, "width_um", -1)


def test_temperature_and_recombination_dependence():
    l = Layer("bulk", 1.0, 0.0, radiative=1e-10, auger_n=1e-29, auger_p=1e-30, traps=())
    d = Device(Project("recombination", (l,)))
    s = d.equilibrium()
    y = s.variables.reshape(-1, 3).copy()
    y[:, 1] += 0.5
    n, p, _, _, r = d.fields(y.ravel())
    np.testing.assert_allclose(
        r, (n * p - d.ni**2) * (l.radiative + l.auger_n * n + l.auger_p * p), rtol=1e-12
    )
    assert Device(replace(d.project, temperature=320.0)).ni[0] > d.ni[0]
