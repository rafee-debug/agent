"""Versioned project model. Length cm internally, voltage V, energy eV, time s."""

from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path


def finite(value, name):
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not math.isfinite(value)
    ):
        raise ValueError(f"{name} must be a finite number")


@dataclass(frozen=True)
class Trap:
    """Single SRH level. Energy measured above the intrinsic level; lifetimes s."""

    tau_n: float = 1e-6
    tau_p: float = 1e-6
    offset_ev: float = 0.0
    density: float = 0.0
    charge: str = "neutral"

    def __post_init__(self):
        for key in ("tau_n", "tau_p", "offset_ev", "density"):
            finite(getattr(self, key), key)
        if min(self.tau_n, self.tau_p) <= 0:
            raise ValueError("Capture lifetimes must be positive")
        if self.charge not in ("neutral", "donor", "acceptor") or self.density < 0:
            raise ValueError("Invalid SRH trap charge or density")
        if (self.charge == "neutral") != (self.density == 0):
            raise ValueError(
                "Give a positive density for a donor or acceptor level; neutral lifetimes are effective"
            )


@dataclass(frozen=True)
class InterfaceTrap:
    """Neutral SRH sheet. Speeds in cm/s, level above the higher valence edge."""

    sn_left: float
    sn_right: float
    sp_left: float
    sp_right: float
    above_ev: float

    def __post_init__(self):
        for name, value in vars(self).items():
            finite(value, name)
            if value < 0:
                raise ValueError("Negative interface trap parameter")
        if not (self.sn_left + self.sn_right and self.sp_left + self.sp_right):
            raise ValueError("Interface trap requires both carrier species")


@dataclass(frozen=True)
class Layer:
    name: str
    width_um: float
    doping: float
    eg: float = 1.12
    chi: float = 4.05
    eps: float = 11.7
    nc: float = 2.8e19
    nv: float = 1.04e19
    mu_n: float = 1350.0
    mu_p: float = 480.0
    doping_end: float | None = None
    radiative: float = 0.0
    auger_n: float = 0.0
    auger_p: float = 0.0
    alpha: float = 1e4
    absorption_table: tuple = ()
    traps: tuple = field(default_factory=lambda: (Trap(),))

    def __post_init__(self):
        if not self.name.strip():
            raise ValueError("Give the layer a name")
        for key in (
            "width_um",
            "eg",
            "eps",
            "nc",
            "nv",
            "mu_n",
            "mu_p",
            "alpha",
            "radiative",
            "auger_n",
            "auger_p",
            "doping",
            "chi",
        ):
            val = getattr(self, key)
            finite(val, key)
            if key not in ("doping", "chi") and (
                val < 0
                or (
                    val == 0
                    and key in ("width_um", "eg", "eps", "nc", "nv", "mu_n", "mu_p")
                )
            ):
                raise ValueError(f"Invalid {key} for {self.name}")
        if self.doping_end is not None:
            finite(self.doping_end, "doping_end")
        check_pairs(self.absorption_table, "absorption table", increasing=True)
        if any(not isinstance(t, Trap) for t in self.traps):
            raise ValueError("Invalid trap")


def check_pairs(pairs, label, increasing=False):
    prev = 0.0
    for x, y in pairs:
        finite(x, label)
        finite(y, label)
        if x <= 0 or y < 0 or (increasing and x <= prev):
            raise ValueError(f"Invalid {label}")
        prev = x


@dataclass(frozen=True)
class Project:
    name: str
    layers: tuple[Layer, ...]
    temperature: float = 300.0
    # Each bin contains integrated incident photons cm^-2 s^-1 at wavelength nm.
    spectrum: tuple = ((650.0, 3.2e17),)
    cells_per_layer: int = 40
    series: float = 0.0
    shunt_conductance: float = 0.0
    # Neutral midgap sheet SRH, symmetric capture speed cm/s, first cell to right.
    interface_s: tuple = ()
    mesh_grading: float = 0.0
    left_contact: tuple = (None, None)
    right_contact: tuple = (None, None)
    left_work_function: float | None = None
    right_work_function: float | None = None
    generation_profile: tuple = ()  # depth in um, volumetric pairs per cm³ per s
    profile_incident_power: float | None = None  # W/cm² when an external G(x) is used
    mesh_fractions: tuple = ()  # optional faces within each layer, from zero to one
    method: str = "newton"
    max_iterations: int = 100
    tolerance: float = 2e-8
    # When present, these replace the one-sided interface_s approximation.
    interface_traps: tuple[InterfaceTrap, ...] = ()

    def __post_init__(self):
        if not self.layers or not all(isinstance(l, Layer) for l in self.layers):
            raise ValueError("At least one material layer is required")
        if (
            isinstance(self.cells_per_layer, bool)
            or not isinstance(self.cells_per_layer, int)
            or self.cells_per_layer < 2
        ):
            raise ValueError("At least two cells per layer are required")
        for key in ("temperature", "series", "shunt_conductance", "mesh_grading"):
            finite(getattr(self, key), key)
        if (
            self.temperature <= 0
            or min(self.series, self.shunt_conductance, self.mesh_grading) < 0
            or self.mesh_grading > 5
        ):
            raise ValueError("Invalid project parameters")
        if self.interface_s and len(self.interface_s) != len(self.layers) - 1:
            raise ValueError("Supply one interface speed per internal boundary")
        if self.interface_traps and (
            len(self.interface_traps) != len(self.layers) - 1
            or not all(isinstance(t, InterfaceTrap) for t in self.interface_traps)
        ):
            raise ValueError("Supply one interface trap per internal boundary")
        for s in self.interface_s:
            finite(s, "interface_s")
            if s < 0:
                raise ValueError("Interface speed must be nonnegative")
        check_pairs(self.spectrum, "spectrum")
        if (
            self.method not in ("newton", "gummel")
            or type(self.max_iterations) is not int
            or self.max_iterations < 1
        ):
            raise ValueError("Select newton or gummel and a positive iteration limit")
        finite(self.tolerance, "tolerance")
        if not 0 < self.tolerance <= 1e-3:
            raise ValueError("Tolerance must be positive and at most 1e-3")
        if self.mesh_fractions:
            if len(self.mesh_fractions) != len(self.layers):
                raise ValueError("Supply separate mesh faces for each layer")
            for faces in self.mesh_fractions:
                if len(faces) < 3 or faces[0] != 0 or faces[-1] != 1:
                    raise ValueError(
                        "Mesh fractions must span 0 through 1 with at least two cells"
                    )
                for a, b in zip(faces, faces[1:]):
                    finite(b, "mesh fraction")
                    if b <= a:
                        raise ValueError("Mesh fractions must increase")
        for value in (
            self.left_work_function,
            self.right_work_function,
            self.profile_incident_power,
        ):
            if value is not None:
                finite(value, "work function or incident power")
                if value <= 0:
                    raise ValueError(
                        "Work functions and declared incident power must be positive"
                    )
        if self.generation_profile:
            end = sum(l.width_um for l in self.layers)
            previous = -1.0
            for x, g in self.generation_profile:
                finite(x, "depth")
                finite(g, "generation")
                if x <= previous or g < 0:
                    raise ValueError(
                        "Supply increasing depths and nonnegative generation"
                    )
                previous = x
            if self.generation_profile[0][0] != 0 or not math.isclose(
                previous, end, rel_tol=1e-10
            ):
                raise ValueError(
                    "Generation profile must span both contacts in micrometres"
                )
        for contact in (self.left_contact, self.right_contact):
            if len(contact) != 2:
                raise ValueError("Contacts require electron and hole surface speeds")
            for speed in contact:
                if speed is not None:
                    finite(speed, "contact speed")
                    if speed < 0:
                        raise ValueError("Contact speeds must be nonnegative")

    def to_dict(self):
        return {"schema": 1, **asdict(self)}

    def save(self, path):
        Path(path).write_text(
            json.dumps(self.to_dict(), indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )

    @classmethod
    def from_dict(cls, data):
        raw = dict(data)
        if raw.pop("schema", None) != 1:
            raise ValueError("Unsupported device project schema")
        layers = []
        for item in raw.pop("layers"):
            layer = dict(item)
            if "traps" in layer:
                layer["traps"] = tuple(Trap(**t) for t in layer["traps"])
            if "absorption_table" in layer:
                layer["absorption_table"] = tuple(map(tuple, layer["absorption_table"]))
            layers.append(Layer(**layer))
        if "spectrum" in raw:
            raw["spectrum"] = tuple(map(tuple, raw["spectrum"]))
        if "interface_traps" in raw:
            raw["interface_traps"] = tuple(InterfaceTrap(**t) for t in raw["interface_traps"])
        if "generation_profile" in raw:
            raw["generation_profile"] = tuple(map(tuple, raw["generation_profile"]))
        if "mesh_fractions" in raw:
            raw["mesh_fractions"] = tuple(map(tuple, raw["mesh_fractions"]))
        for key in ("interface_s", "left_contact", "right_contact"):
            if key in raw:
                raw[key] = tuple(raw[key])
        return cls(layers=tuple(layers), **raw)

    @classmethod
    def load(cls, path):
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def silicon():
    return Project(
        "Silicon n–p junction",
        (Layer("n emitter", 0.4, 1e17), Layer("p base", 4.0, -1e16)),
        mesh_grading=1.6,
    )


# Editable illustrative input values; no fitted outputs or device certifications.
MATERIALS = {
    "Silicon": Layer("Silicon", 1.0, 0.0),
    "CdTe": Layer(
        "CdTe",
        2.0,
        -1e15,
        eg=1.45,
        chi=4.3,
        eps=10.2,
        nc=8e17,
        nv=1.8e19,
        mu_n=320.0,
        mu_p=40.0,
        alpha=5e4,
    ),
    "CIGS": Layer(
        "CIGS",
        2.0,
        -1e16,
        eg=1.18,
        chi=4.5,
        eps=13.6,
        nc=2.2e18,
        nv=1.8e19,
        mu_n=100.0,
        mu_p=25.0,
        alpha=5e4,
    ),
    "Perovskite": Layer(
        "Perovskite",
        0.6,
        0.0,
        eg=1.55,
        chi=3.9,
        eps=25.0,
        nc=1e18,
        nv=1e18,
        mu_n=10.0,
        mu_p=10.0,
        alpha=8e4,
    ),
}
