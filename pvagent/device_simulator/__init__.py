"""Optional JSON-compatible tool for HelioLoop researchers and external agents."""


def simulate(project, internal_voltages, illumination_scale=1.0, light_ramp=()):
    """Run a versioned project. Positive terminal current enters its right contact."""
    from device_simulator.helioloop_device import Device, Project, metrics, sweep
    import numpy as np

    device = Device(Project.from_dict(project))
    initial = None
    for light in light_ramp:
        initial = device.solve(0.0, light, initial)
    curve, states = sweep(device, internal_voltages, light=illumination_scale, initial=initial)
    result = {
        "terminal_voltage_V": curve[:, 0].tolist(),
        "current_density_A_cm2": curve[:, 1].tolist(),
        "incident_W_cm2": device.incident * illumination_scale,
        "max_current_spread_A_cm2": max(
            float(np.ptp(device.currents(s))) for s in states
        ),
    }
    try:
        result["metrics"] = metrics(curve, result["incident_W_cm2"])
    except ValueError as error:
        result["operating_points_unavailable"] = str(error)
    return result
