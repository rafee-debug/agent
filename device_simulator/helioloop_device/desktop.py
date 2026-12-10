"""Tk desktop front end. Numerical work runs in a single background worker."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from . import (
    Device,
    Project,
    MATERIALS,
    LinearResponse,
    sweep,
    metrics,
    silicon,
    batch,
    optimize,
    sensitivity,
    save_table,
)
from .io import read_layers, read_generation, read_irradiance
from .scaps_input import read_scaps_electrical

BLUE, GREEN, INK = "#206a9c", "#167958", "#173246"
MODES = (
    "J–V curve",
    "Energy bands",
    "Carriers",
    "Field",
    "Currents",
    "Generation and recombination",
    "EQE",
    "C–V",
    "C–f",
    "Parameter sweep",
    "Sensitivity",
    "Optimize power",
)
UNITS = {
    "width_um": "µm",
    "doping": "cm⁻³, donors positive",
    "doping_end": "cm⁻³, optional",
    "eg": "eV",
    "chi": "eV",
    "eps": "relative",
    "nc": "cm⁻³",
    "nv": "cm⁻³",
    "mu_n": "cm²/V/s",
    "mu_p": "cm²/V/s",
    "radiative": "cm³/s",
    "auger_n": "cm⁶/s",
    "auger_p": "cm⁶/s",
    "alpha": "cm⁻¹",
    "temperature": "K",
    "series": "Ω cm²",
    "shunt_conductance": "S/cm²",
    "interface_s": "cm/s",
    "left_contact": "Sn, Sp in cm/s",
    "right_contact": "Sn, Sp in cm/s",
    "spectrum": "nm, photons/cm²/s per bin",
    "absorption_table": "nm, cm⁻¹",
    "mesh_grading": "0–5",
    "left_work_function": "eV, optional",
    "right_work_function": "eV, optional",
    "generation_profile": "µm, cm⁻³ s⁻¹",
    "profile_incident_power": "W/cm²",
}


class Editor(tk.Toplevel):
    def __init__(self, parent, title, values, accept):
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.grab_set()
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        entries = {}
        for j, (key, value) in enumerate(values.items()):
            col, row = divmod(j, 10)
            panel = ttk.Frame(body, padding=(4, 2))
            panel.grid(row=row, column=col, sticky="ew")
            unit = UNITS.get(key)
            ttk.Label(
                panel, text=key.replace("_", " ") + (f"  ·  {unit}" if unit else "")
            ).pack(anchor="w")
            entry = ttk.Entry(panel, width=36)
            entry.insert(
                0,
                value
                if isinstance(value, str)
                else json.dumps(value, ensure_ascii=False),
            )
            entry.pack(fill="x")
            entries[key] = entry

        def submit():
            try:
                data = {
                    k: (e.get() if isinstance(values[k], str) else json.loads(e.get()))
                    for k, e in entries.items()
                }
                accept(data)
                self.destroy()
            except Exception as e:
                messagebox.showerror("Invalid settings", str(e), parent=self)

        ttk.Button(body, text="Apply", command=submit).grid(
            row=11, column=0, pady=(12, 0), sticky="w"
        )
        self.bind("<Escape>", lambda _: self.destroy())


def calculate(project, mode, low, high, count, voltage, light, frequency, scan):
    d = Device(project)
    bias = np.linspace(low, high, count)
    details = ""
    if mode == "J–V curve":
        curve, states = sweep(d, bias, light)
        data = {
            "Terminal voltage (V)": curve[:, 0],
            "Current density (mA/cm²)": 1e3 * curve[:, 1],
        }
        try:
            m = metrics(curve, d.incident * light)
            details = (
                f"Voc  {m['Voc_V']:.4f} V     Jsc  {1000 * m['Jsc_A_cm2']:.3f} mA/cm²     "
                f"FF  {100 * m['FF']:.2f}%"
            )
            if m["PCE_percent"] is not None:
                details += f"     PCE  {m['PCE_percent']:.3f}%"
        except ValueError as exc:
            details = str(exc)
    elif mode in MODES[1:6]:
        s = d.solve(voltage, light)
        nodes, edges = d.profile(s)
        profiles = {
            "Energy bands": (
                nodes,
                ("Ec_eV", "Ev_eV", "Efn_eV", "Efp_eV"),
                "Energy (eV)",
            ),
            "Carriers": (nodes, ("n_cm3", "p_cm3"), "Density (cm⁻³)"),
            "Field": (edges, ("field_V_cm",), "Field (V/cm)"),
            "Currents": (edges, ("Jn_A_cm2", "Jp_A_cm2"), "Current density (A/cm²)"),
            "Generation and recombination": (
                nodes,
                ("generation_cm3_s", "recombination_cm3_s"),
                "Rate (cm⁻³ s⁻¹)",
            ),
        }
        table, keys, unit = profiles[mode]
        data = {"Position (µm)": table["x_um"], **{key: table[key] for key in keys}}
        return data, unit, f"Internal bias  {s.internal_v:g} V"
    elif mode == "EQE":
        wavelengths = np.linspace(350, 1250, count)
        data = {
            "Wavelength (nm)": wavelengths,
            "EQE": LinearResponse(d, d.solve(voltage, light)).eqe(wavelengths),
        }
    elif mode == "C–V":
        curve, states = sweep(d, bias, light)
        cap = [
            LinearResponse(d, s).admittance(frequency).imag / (2 * np.pi * frequency)
            for s in states
        ]
        data = {"Terminal voltage (V)": curve[:, 0], "Capacitance (F/cm²)": cap}
    elif mode == "C–f":
        freq = np.geomspace(10, 1e7, count)
        ac = LinearResponse(d, d.solve(voltage, light))
        data = {
            "Frequency (Hz)": freq,
            "Capacitance (F/cm²)": [
                ac.admittance(f).imag / (2 * np.pi * f) for f in freq
            ],
        }
    else:
        layer, key, lo, hi, n = scan
        if mode == "Parameter sweep":
            rows = list(batch(project, bias, layer, key, np.linspace(lo, hi, n)))
            data = {
                key: [row[0] for row in rows],
                "Pmp (W/cm²)": [row[1]["Pmp_W_cm2"] for row in rows],
            }
        elif mode == "Sensitivity":
            center, step = (lo + hi) / 2, (hi - lo) / 2
            m = sensitivity(project, bias, layer, key, center, step)
            data = {key: [center], "dPmp / d(parameter)": [m["Pmp_W_cm2"]]}
            details = f"Centered difference over [{lo:g}, {hi:g}]"
        else:
            m = optimize(project, bias, layer, key, (lo, hi), (hi - lo) * 0.001)
            data = {key: [m["value"]], "Pmp (W/cm²)": [m["Pmp_W_cm2"]]}
            details = f"{key} = {m['value']:.6g}     Pmp = {m['Pmp_W_cm2']:.6g} W/cm²"
    return data, list(data)[1], details


class Studio:
    def __init__(self, root, project=None):
        self.root, self.project = root, project or silicon()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future, self.data = None, None
        root.title("HelioLoop Device Simulator")
        root.geometry("1160x760")
        theme = ttk.Style(root)
        theme.theme_use("clam")
        theme.configure(".", font=("TkDefaultFont", 10))
        theme.configure(
            "Title.TLabel", font=("TkDefaultFont", 17, "bold"), foreground=INK
        )
        theme.configure(
            "Run.TButton", foreground="white", background=GREEN, padding=(18, 8)
        )
        theme.map("Run.TButton", background=[("active", "#105d44")])
        shell = ttk.Frame(root, padding=14)
        shell.pack(fill="both", expand=True)
        head = ttk.Frame(shell)
        head.pack(fill="x", pady=(0, 12))
        ttk.Label(
            head, text="HelioLoop  /  Device Simulator", style="Title.TLabel"
        ).pack(side="left")
        for label, cmd in (
            ("Save project", self.save),
            ("Open project", self.open),
            ("New", self.new),
        ):
            ttk.Button(head, text=label, command=cmd).pack(side="right", padx=2)
        inputs = ttk.Menubutton(head, text="Import ▾")
        menu = tk.Menu(inputs, tearoff=False)
        for title, kind in (
            ("SCAPS electrical stack (.def, dark)", "scaps"),
            ("Layer stack CSV", "layers"),
            ("Irradiance spectrum CSV", "spectrum"),
            ("SCAPS generation profile", "generation"),
        ):
            menu.add_command(label=title, command=lambda k=kind: self.import_input(k))
        inputs.configure(menu=menu)
        inputs.pack(side="right")
        panes = ttk.Panedwindow(shell, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left, right = (
            ttk.Frame(panes, padding=(0, 0, 10, 0)),
            ttk.Frame(panes, padding=(10, 0, 0, 0)),
        )
        panes.add(left, weight=0)
        panes.add(right, weight=1)
        ttk.Label(left, text="Device structure", style="Title.TLabel").pack(anchor="w")
        self.stack = tk.Canvas(
            left, height=54, background="#f0f4f5", highlightthickness=0
        )
        self.stack.pack(fill="x", pady=8)
        self.layers = ttk.Treeview(
            left,
            columns=("d", "dop"),
            show="tree headings",
            height=5,
            selectmode="browse",
        )
        for key, name, w in (
            ("#0", "Layer", 105),
            ("d", "µm", 48),
            ("dop", "Doping (cm⁻³)", 107),
        ):
            self.layers.heading(key, text=name)
            self.layers.column(key, width=w, stretch=True)
        self.layers.pack(fill="x")
        self.layers.bind("<Double-1>", lambda _: self.edit_layer())
        tools = ttk.Frame(left)
        tools.pack(fill="x", pady=5)
        for label, cmd in (
            ("Add", self.add),
            ("Edit", self.edit_layer),
            ("Remove", self.remove),
            ("↑", lambda: self.move(-1)),
            ("↓", lambda: self.move(1)),
        ):
            ttk.Button(tools, text=label, width=6, command=cmd).pack(
                side="left", padx=1
            )
        ttk.Button(
            left, text="Device, contacts and illumination…", command=self.settings
        ).pack(fill="x", pady=(2, 12))
        ttk.Label(left, text="Measurement", font=("TkDefaultFont", 12, "bold")).pack(
            anchor="w"
        )
        self.mode = tk.StringVar(value=MODES[0])
        ttk.Combobox(left, textvariable=self.mode, values=MODES, state="readonly").pack(
            fill="x", pady=5
        )
        self.inputs = {}
        form = ttk.Frame(left)
        form.pack(fill="x")
        for i, (key, v) in enumerate(
            (
                ("Sweep start (V)", 0),
                ("Sweep end (V)", 0.62),
                ("Points", 41),
                ("Profile bias (V)", 0),
                ("Illumination scale", 1),
                ("C–V frequency (Hz)", 1e5),
            )
        ):
            ttk.Label(form, text=key).grid(row=i, column=0, sticky="w", pady=2)
            entry = ttk.Entry(form, width=12)
            entry.insert(0, str(v))
            entry.grid(row=i, column=1, sticky="ew", padx=6)
            self.inputs[key] = entry
        self.scan = {
            "layer": None,
            "parameter": "series",
            "minimum": 0.0,
            "maximum": 3.0,
            "samples": 5,
        }
        ttk.Button(
            left,
            text="Sweep and optimization settings…",
            command=lambda: Editor(
                root, "Experiment settings", self.scan, self.set_scan
            ),
        ).pack(fill="x", pady=6)
        self.run_button = ttk.Button(
            left, text="Run measurement", command=self.run, style="Run.TButton"
        )
        self.run_button.pack(fill="x")
        self.title = tk.StringVar()
        ttk.Label(right, textvariable=self.title, style="Title.TLabel").pack(anchor="w")
        self.figure = Figure(figsize=(6, 4), dpi=100, layout="constrained")
        self.ax = self.figure.add_subplot()
        self.canvas = FigureCanvasTkAgg(self.figure, master=right)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        controls = ttk.Frame(right)
        controls.pack(fill="x")
        self.toolbar = NavigationToolbar2Tk(self.canvas, controls, pack_toolbar=False)
        self.toolbar.pack(side="left")
        ttk.Button(controls, text="Export CSV", command=self.export).pack(side="right")
        self.msg = tk.StringVar(value="Select a measurement and run the solver.")
        ttk.Label(shell, textvariable=self.msg, wraplength=1050).pack(
            anchor="w", pady=(8, 0)
        )
        self.refresh()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def refresh(self):
        self.title.set(self.project.name)
        self.layers.delete(*self.layers.get_children())
        self.stack.delete("all")
        colors = ("#196f64", "#367faa", "#826795", "#a16a38")
        x = 0
        for i, l in enumerate(self.project.layers):
            self.layers.insert(
                "",
                "end",
                iid=str(i),
                text=l.name,
                values=(f"{l.width_um:g}", f"{l.doping:.2g}"),
            )
            end = x + 280 / len(self.project.layers)
            self.stack.create_rectangle(
                x, 6, end, 46, fill=colors[i % 4], outline="white"
            )
            self.stack.create_text(
                (x + end) / 2, 26, text=l.name[:14], fill="white", width=end - x - 2
            )
            x = end
        self.layers.selection_set("0")
        self.data = None
        self.ax.clear()
        boundaries = np.r_[0.0, np.cumsum([l.width_um for l in self.project.layers])]
        conduction = np.array([-l.chi for l in self.project.layers])
        valence = conduction - [l.eg for l in self.project.layers]
        self.ax.stairs(
            conduction, boundaries, color=BLUE, baseline=None, label="Conduction band"
        )
        self.ax.stairs(
            valence, boundaries, color=GREEN, baseline=None, label="Valence band"
        )
        self.ax.set(
            xlabel="Position (µm)",
            ylabel="Energy relative to vacuum (eV)",
            title="Material band edges at zero electrostatic potential",
        )
        self.ax.legend()
        self.ax.grid(alpha=0.2)
        self.canvas.draw_idle()

    def update(self, raw):
        self.project = Project.from_dict(raw)
        self.refresh()

    def new(self):
        self.project = silicon()
        self.refresh()

    def open(self):
        p = filedialog.askopenfilename(filetypes=[("Device project", "*.json")])
        if p:
            try:
                self.project = Project.load(p)
                self.refresh()
            except Exception as e:
                messagebox.showerror("Open project", str(e))

    def import_input(self, kind):
        from dataclasses import replace

        ext = {"generation": "*.gen", "scaps": "*.def"}.get(kind, "*.csv")
        path = filedialog.askopenfilename(filetypes=[("Input data", ext)])
        if not path:
            return
        try:
            if kind == "layers":
                project = read_layers(path)
            elif kind == "scaps":
                project = read_scaps_electrical(path)
            elif kind == "spectrum":
                project = replace(
                    self.project,
                    spectrum=read_irradiance(path),
                    generation_profile=(),
                    profile_incident_power=None,
                )
            else:
                project = replace(
                    self.project,
                    generation_profile=read_generation(path),
                    profile_incident_power=None,
                )
            self.project = project
            self.refresh()
            if kind == "scaps":
                self.msg.set(
                    "Imported electrical inputs at 300 K. Add a generation profile or specify absorption and a spectrum for illuminated measurements."
                )
        except Exception as e:
            messagebox.showerror("Import input", str(e))

    def save(self):
        p = filedialog.asksaveasfilename(
            defaultextension=".json", filetypes=[("Device project", "*.json")]
        )
        if p:
            self.project.save(p)

    def selected(self):
        return int(self.layers.selection()[0])

    def edit_layer(self):
        i = self.selected()
        raw = self.project.to_dict()
        ls = list(raw["layers"])

        def apply(values):
            ls[i] = values
            self.update(dict(raw, layers=ls))

        Editor(self.root, "Layer and defects", ls[i], apply)

    def settings(self):
        raw = self.project.to_dict()
        values = {k: v for k, v in raw.items() if k not in ("layers", "schema")}
        Editor(
            self.root,
            "Device settings",
            values,
            lambda changed: self.update(dict(raw, **changed)),
        )

    def add(self):
        popup = tk.Toplevel(self.root)
        popup.title("Material library")
        for name, layer in MATERIALS.items():

            def select(l=layer):
                raw = self.project.to_dict()
                try:
                    speeds = [*raw["interface_s"], 0.0] if raw["interface_s"] else []
                    self.update(
                        dict(
                            raw,
                            layers=[*raw["layers"], asdict(l)],
                            interface_s=speeds,
                            mesh_fractions=[],
                        )
                    )
                except ValueError as exc:
                    messagebox.showerror("Layer stack", str(exc), parent=popup)
                    return
                popup.destroy()

            ttk.Button(popup, text=name, command=select).pack(fill="x", padx=16, pady=4)

    def remove(self):
        raw = self.project.to_dict()
        if len(raw["layers"]) > 1:
            i = self.selected()
            speeds = list(raw["interface_s"])
            if speeds:
                speeds.pop(min(i, len(speeds) - 1))
            try:
                self.update(
                    dict(
                        raw,
                        layers=[l for j, l in enumerate(raw["layers"]) if j != i],
                        interface_s=speeds,
                        mesh_fractions=[],
                    )
                )
            except ValueError as exc:
                messagebox.showerror("Layer stack", str(exc))

    def move(self, direction):
        i = self.selected()
        raw = self.project.to_dict()
        layers = list(raw["layers"])
        j = i + direction
        if 0 <= j < len(layers):
            layers[i], layers[j] = layers[j], layers[i]
            self.update(dict(raw, layers=layers))
            self.layers.selection_set(str(j))

    def set_scan(self, settings):
        if settings["maximum"] <= settings["minimum"] or settings["samples"] < 2:
            raise ValueError("Increase the upper bound and use at least two samples")
        self.scan = settings

    def run(self):
        try:
            low, high, num, bias, light, freq = [
                float(e.get()) for e in self.inputs.values()
            ]
            if not num.is_integer() or num < 2 or freq <= 0:
                raise ValueError("Use an integer point count ≥2 and positive frequency")
            s = self.scan
            args = (
                s["layer"],
                s["parameter"],
                s["minimum"],
                s["maximum"],
                s["samples"],
            )
            if self.mode.get() in MODES[-3:] and light != 1:
                raise ValueError(
                    "Parameter experiments use the project's spectrum at unit scale"
                )
            self.request = (self.project, self.mode.get())
            self.future = self.pool.submit(
                calculate, *self.request, low, high, int(num), bias, light, freq, args
            )
            self.run_button.state(["disabled"])
            self.msg.set("Solving…")
            self.root.after(100, self.finish)
        except Exception as e:
            messagebox.showerror("Measurement", str(e))

    def finish(self):
        if not self.future.done():
            self.root.after(100, self.finish)
            return
        self.run_button.state(["!disabled"])
        try:
            data, unit, note = self.future.result()
            p, mode = self.request
            if self.project is not p:
                self.msg.set(
                    "Device changed during calculation. Run again for this project."
                )
                return
            self.data = data
            self.ax.clear()
            self.ax.set_axis_on()
            x, *ys = list(data)
            for j, key in enumerate(ys):
                self.ax.plot(
                    data[x],
                    data[key],
                    label=key,
                    color=(BLUE, GREEN, "#a16238", "#805997")[j % 4],
                    marker="o" if len(data[x]) < 3 else None,
                )
            self.ax.set(xlabel=x, ylabel=unit, title=mode)
            if len(ys) > 1:
                self.ax.legend()
            if mode == "Carriers":
                self.ax.set_yscale("log")
            if mode == "C–f":
                self.ax.set_xscale("log")
            self.ax.grid(alpha=0.22)
            self.canvas.draw_idle()
            self.msg.set(note or f"{len(data[x])} points calculated.")
        except Exception as e:
            self.msg.set(str(e))
            messagebox.showerror("Calculation failed", str(e))

    def export(self):
        if self.data is None:
            return
        p = filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("Scientific data", "*.csv")]
        )
        if p:
            save_table(p, self.data)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()


def main():
    root = tk.Tk()
    Studio(root)
    root.mainloop()
