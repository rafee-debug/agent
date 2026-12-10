from dataclasses import replace
from pathlib import Path
import numpy as np
import pytest
from helioloop_device import (
    Device,
    LinearResponse,
    Project,
    Trap,
    silicon,
    adapt,
    batch,
    optimize,
    sensitivity,
)
from helioloop_device.io import read_generation, read_layers, read_irradiance
from helioloop_device.engine import Q, HC

DATA = Path(__file__).resolve().parents[1] / "validation" / "data"


@pytest.mark.parametrize("charge", ["donor", "acceptor"])
def test_charged_traps_conserve_charge(charge):
    p = silicon()
    t = Trap(1e-6, 2e-6, 0.15, 1e16, charge)
    d = Device(
        replace(
            p,
            cells_per_layer=15,
            layers=(p.layers[0], replace(p.layers[1], traps=(t,))),
        )
    )
    s = d.equilibrium()
    n, holes, *_ = d.fields(s.variables)
    rho = d.trap_charge(n, holes)[0] + d.doping + holes - n
    u = s.variables.reshape(-1, 3)[:, 0]
    flux = d.flux_factor * np.diff(u)
    assert abs(flux[-1] - flux[0] + Q * (rho @ d.width)) < 1e-15
    assert np.max(abs(rho[[0, -1]])) < 1e4
    s = d.solve(0.15, 0.1)
    assert np.ptp(d.currents(s)) < 1e-7
    ac = LinearResponse(d, s)
    g = ac.admittance(0)
    dg = (
        d.terminal(d.solve(0.1501, 0.1, s))[1] - d.terminal(d.solve(0.1499, 0.1, s))[1]
    ) / 0.0002
    assert g.real == pytest.approx(dg, rel=5e-5)
    assert ac.admittance(0.1).real == pytest.approx(g.real, rel=1e-6)
    assert np.isfinite(ac.admittance(1e6))


def test_adaptive_faces_gummel_and_state_ownership():
    p = replace(silicon(), cells_per_layer=12)
    d = Device(p)
    s = d.solve(0.1, 0.01)
    fine = adapt(d, s, 0.015)
    assert fine.count > d.count
    assert fine.terminal(fine.solve(0.1, 0.01))[1] == pytest.approx(
        d.terminal(s)[1], rel=0.01
    )
    other = Device(replace(p, method="gummel"))
    assert other.terminal(other.solve(0.1, 0.01))[1] == pytest.approx(
        d.terminal(s)[1], rel=1e-6
    )
    with pytest.raises(ValueError):
        other.solve(0.1, 0.01, s)


def test_external_inputs_and_schottky_contact(tmp_path):
    layers = tmp_path / "layers.csv"
    layers.write_text("name,width_um,doping\nemitter,0.5,1e16\nbase,1.5,-1e16\n")
    p = read_layers(layers)
    f = tmp_path / "gen.gen"
    f.write_text("> x(um)  G(m^-3 s^-1)\n0 1e26\n1 3e26\n2 1e26\n")
    d = Device(
        replace(p, generation_profile=read_generation(f), right_work_function=4.9)
    )
    assert d.generation @ d.width == pytest.approx(2e20 * 2e-4)
    assert d.incident == 0
    s = d.equilibrium()
    assert d.profile(s)[0]["Ec_eV"][-1] == pytest.approx(4.9 - d.chi[-1])
    f = tmp_path / "spectrum.csv"
    f.write_text("wavelength_nm,irradiance_W_m2_nm\n500,1\n550,1\n600,1\n")
    spec = read_irradiance(f)
    assert sum(HC / wl * phi for wl, phi in spec) == pytest.approx(0.01)


def test_native_reference_silicon():
    folder = DATA / "silicon"
    d = Device(Project.load(folder / "project.json"))
    with np.load(folder / "native.npz") as f:
        iv = f["iv"]
        _, j = d.terminal(d.solve())
        assert j == pytest.approx(iv[0, 1] * 0.001, abs=1e-5)
    with np.load(folder / "reflected.npz") as f:
        response = LinearResponse(d, d.solve())
        ac = f["cf"][4]
        assert response.admittance(ac[0]).imag * 1e9 / (
            2 * np.pi * ac[0]
        ) == pytest.approx(ac[1], rel=0.01)
        qe = f["qe"]
        np.testing.assert_allclose(
            LinearResponse(d, d.equilibrium()).eqe(qe[:, 0]), qe[:, 1] / 100, atol=0.001
        )


def test_research_workflows():
    p = replace(silicon(), cells_per_layer=8)
    v = np.linspace(-0.05, 0.65, 9)
    rows = list(batch(p, v, None, "series", [0.0, 0.5]))
    assert rows[0][1]["Pmp_W_cm2"] > rows[1][1]["Pmp_W_cm2"]
    assert sensitivity(p, v, None, "series", 0.5, 0.1)["Pmp_W_cm2"] < 0
    assert optimize(p, v, None, "series", (0.0, 1.0), 0.2)["value"] == 0.0


def test_scaps_electrical_subset(tmp_path):
    from validation.native import cases, deck
    from helioloop_device.scaps_input import read_scaps_electrical

    _, p = next(cases())
    path = tmp_path / "matched.def"
    text = deck(p)
    path.write_text(text, "latin1")
    imported = read_scaps_electrical(path)
    assert imported.spectrum == () and imported.layers[0].alpha == 0
    for before, after in zip(p.layers, imported.layers):
        assert after.width_um == pytest.approx(before.width_um)
        assert after.doping == pytest.approx(before.doping)
        assert after.traps[0].tau_n == pytest.approx(before.traps[0].tau_n)
    d, e = Device(p), Device(replace(imported, mesh_grading=p.mesh_grading))
    assert e.terminal(e.solve(0.3, 0))[1] == pytest.approx(
        d.terminal(d.solve(0.3, 0))[1], rel=1e-6
    )
    path.write_text(
        text.replace("Tunneling in layer: 0", "Tunneling in layer: 1"), "latin1"
    )
    with pytest.raises(ValueError, match="tunneling"):
        read_scaps_electrical(path)
