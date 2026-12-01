"""Estimate masses or absorption for a uniform flat XAS sample and cell."""

import argparse
import math
from pathlib import Path
import sys

from xafs_state import read_json, save_json
from feff_identity import edge_name


def physics():
    try:
        import xraylib
    except ImportError:
        sys.path.append(str(Path(__file__).resolve().parents[1] / ".deps" / "python"))
        try:
            import xraylib
        except ImportError as exc:
            raise ValueError(
                "Install requirements-preparation.txt in this Python environment"
            ) from exc
    return xraylib


def positive(value, name, allow_zero=False):
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or (value < 0 if allow_zero else value <= 0)
    ):
        raise ValueError(
            f"{name} must be finite and {'nonnegative' if allow_zero else 'positive'}"
        )
    return value


def composition(value):
    items = {value: 1.0} if isinstance(value, str) else value
    if not isinstance(items, dict) or not items:
        raise ValueError("Supply a formula or a formula-to-mass-fraction mapping")
    for fraction in items.values():
        positive(fraction, "mass fraction")
    if not math.isclose(sum(items.values()), 1.0, abs_tol=1e-6):
        raise ValueError("Mass fractions must sum to 1")
    return items


def plan(cfg):
    lib = physics()
    z = lib.SymbolToAtomicNumber(cfg["absorber"].capitalize())
    edge = edge_name(cfg["edge"])
    e0 = lib.EdgeEnergy(z, getattr(lib, edge + "_SHELL")) * 1000
    below, above = cfg["energies_eV"]
    if not 0 < below < e0 < above or not math.isfinite(above):
        raise ValueError("Energies must bracket the tabulated absorption edge in eV")
    angle = positive(cfg.get("angle_from_normal_deg", 0), "angle from normal", True)
    if angle >= 90:
        raise ValueError("Angle from the layer normal must be below 90 degrees")
    area = positive(cfg["powder_area_cm2"], "uniform powder area")
    projected = area * math.cos(math.radians(angle))
    sample, diluent = composition(cfg["sample"]), composition(cfg["diluent"])
    absorber_fraction = 0.0
    for compound, fraction in sample.items():
        parsed = lib.CompoundParser(compound)
        absorber_fraction += fraction * dict(
            zip(parsed["Elements"], parsed["massFractions"])
        ).get(z, 0.0)
    if absorber_fraction <= 0:
        raise ValueError("The sample composition contains no declared absorber")

    def mu(mix, energy):
        return sum(
            w * lib.CS_Total_CP(formula, energy / 1000) for formula, w in mix.items()
        )

    sm, sp = (mu(sample, e) for e in (below, above))
    dm, dp = (mu(diluent, e) for e in (below, above))
    windows = cfg.get("windows", [])

    def window_depth(e):
        return sum(
            mu(composition(w["material"]), e)
            * positive(w["beam_areal_g_cm2"], "window mass per beam-normal area")
            for w in windows
        )

    wm, wp = map(window_depth, (below, above))
    mode = cfg.get("mode", "transmission")
    if mode not in ("fluorescence", "transmission"):
        raise ValueError("Select transmission or fluorescence")
    if "masses_mg" in cfg:
        powder = positive(cfg["masses_mg"]["sample"], "sample mass") / 1000
        dilution = positive(cfg["masses_mg"]["diluent"], "diluent mass", True) / 1000
    else:
        if mode == "fluorescence":
            raise ValueError(
                "Supply actual/proposed masses for a fluorescence geometry"
            )
        step = positive(cfg["target_step"], "target finite-energy step") - (wp - wm)
        tau = positive(cfg["target_post_tau"], "target post-edge optical depth") - wp
        determinant = (sp - sm) * dp - (dp - dm) * sp
        if abs(determinant) < 1e-10 * max(sp * dp, 1):
            raise ValueError(
                "Sample and diluent absorption cannot independently satisfy both targets"
            )
        powder = projected * (step * dp - (dp - dm) * tau) / determinant
        dilution = projected * ((sp - sm) * tau - sp * step) / determinant
        if powder <= 0 or dilution < -1e-10:
            raise ValueError(
                "No physical nonnegative masses meet both targets; change dilution, targets or detection mode"
            )
        dilution = max(dilution, 0.0)
    pre = (sm * powder + dm * dilution) / projected + wm
    post = (sp * powder + dp * dilution) / projected + wp
    return dict(
        input=cfg,
        edge_energy_eV=e0,
        absorber_mass_fraction=absorber_fraction,
        projected_powder_area_cm2=projected,
        sample_mg=1000 * powder,
        diluent_mg=1000 * dilution,
        absorber_mg=1000 * powder * absorber_fraction,
        total_tau_pre=pre,
        total_tau_post=post,
        predicted_finite_energy_step=post - pre,
        transmission_pre=math.exp(-pre),
        transmission_post=math.exp(-post),
        coefficients_cm2_g={"sample": [sm, sp], "diluent": [dm, dp]},
        window_tau=[wm, wp],
        basis="Uniform flat layer, Beer-Lambert attenuation, xraylib "
        + str(lib.__version__),
        mode=mode,
        measurement="estimated absorption along incident beam; fluorescence yield requires detector and exit geometry",
    )


if __name__ == "__main__":
    import json

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("--output", type=Path)
    a = p.parse_args()
    if a.output and a.output.exists():
        p.error("Choose a new output file")
    result = plan(read_json(a.config))
    if a.output:
        save_json(a.output, result)
    print(json.dumps(result, indent=2, ensure_ascii=False))
