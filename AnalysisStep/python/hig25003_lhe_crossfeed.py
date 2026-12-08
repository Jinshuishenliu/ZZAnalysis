from __future__ import division

import math


REFERENCE_URL = "https://github.com/hexutils/HexUtils/blob/e2a7bb61068f3fadad57d6db17dc2c85f46a5454/AnalysisTools/Miscellaneous/Savvas/CrossFeed.py"
VETO_MODE = "lhe_2l2q_v1"
FIELDS = ("Pt", "Eta", "Phi", "Mass", "Id")
BRANCHES = tuple(prefix + field for prefix in ("LHEDaughter", "LHEAssociatedParticle") for field in FIELDS)
EW_SAMPLES = {
    "VBFTo2e2muJJ_0PMH125Contin_DataMC": "VBFToHiggs0PMContinToZZTo2e2muJJ",
    "VBFTo4eJJ_0PMH125Contin_DataMC": "VBFToHiggs0PMContinToZZTo4eJJ",
    "VBFTo4muJJ_0PMH125Contin_DataMC": "VBFToHiggs0PMContinToZZTo4muJJ",
}


def finite(value):
    return not (math.isnan(value) or math.isinf(value))


def unavailable(reason):
    return dict(status="UNAVAILABLE", reason=reason, masses=[], min_distance_gev=None)


def particles(event, prefix):
    values = [list(getattr(event, prefix + field)) for field in FIELDS]
    if len(set(len(items) for items in values)) != 1:
        raise ValueError("inconsistent_vector_lengths")
    result = []
    for pt, eta, phi, mass, identifier in zip(*values):
        if not all(finite(value) for value in (pt, eta, phi, mass, identifier)):
            raise ValueError("non_finite_particle")
        if pt <= 0. or abs(eta) > 100. or int(identifier) != identifier:
            raise ValueError("invalid_particle")
        longitudinal = pt * math.sinh(eta)
        momentum_squared = pt ** 2 + longitudinal ** 2
        if mass < 0. and mass ** 2 > 1e-10 * max(momentum_squared, 1.):
            raise ValueError("significantly_spacelike_particle")
        energy = math.sqrt(momentum_squared + math.copysign(mass ** 2, mass))
        result.append((int(identifier), (pt * math.cos(phi), pt * math.sin(phi), longitudinal, energy)))
    return result


def invariant_mass(vectors):
    momentum = [math.fsum(vector[index] for vector in vectors) for index in range(4)]
    energy_squared = momentum[3] ** 2
    mass_squared = energy_squared - math.fsum(value ** 2 for value in momentum[:3])
    if not finite(mass_squared) or mass_squared < -1e-12 * max(energy_squared, 1.):
        raise ValueError("invalid_invariant_mass")
    return math.sqrt(max(0., mass_squared))


def classify_lhe_crossfeed(event):
    if not all(hasattr(event, name) for name in BRANCHES):
        return unavailable("missing_lhe_branches")
    try:
        daughters = particles(event, "LHEDaughter")
        associated = particles(event, "LHEAssociatedParticle")
        if len(daughters) != 4 or any(abs(item[0]) not in (11, 13, 15) for item in daughters):
            return unavailable("require_four_charged_lhe_daughters")
        if len(associated) != 2 or any(not 1 <= abs(item[0]) <= 5 for item in associated):
            return unavailable("require_two_associated_lhe_quarks")
        pairs = set()
        for partner in range(1, 4):
            complement = tuple(index for index in range(1, 4) if index != partner)
            if (daughters[0][0] == -daughters[partner][0]
                    and daughters[complement[0]][0] == -daughters[complement[1]][0]):
                pairs.update(((0, partner), complement))
        if not pairs:
            return unavailable("no_complete_ossf_pairing")
        jets = [item[1] for item in associated]
        masses = [invariant_mass([daughters[first][1], daughters[second][1]] + jets)
                  for first, second in sorted(pairs)]
        distance = min(abs(mass - 125.) for mass in masses)
        return dict(status="MATCH" if distance < 0.1 else "NO_MATCH", reason="evaluated",
                    masses=masses, min_distance_gev=distance)
    except (ValueError, OverflowError, TypeError) as error:
        return unavailable(str(error))


def veto_mode(row):
    return (row.get("crossfeed_veto") or "").strip()


def validate_veto_policy(rows):
    samples = {}
    for row in rows:
        mode = veto_mode(row)
        if mode:
            if (mode != VETO_MODE or row["kind"] != "mc" or row["process"] != "EW S+B+I"
                    or row["sample"] not in EW_SAMPLES):
                raise ValueError("LHE cross-feed veto is only configured for the named direct EW samples")
        if row["kind"] == "mc" and row["process"] == "EW S+B+I":
            previous = samples.setdefault(row["sample"], mode)
            if previous != mode:
                raise ValueError("Inconsistent cross-feed veto within one sample")
    return samples


def require_veto_input(metadata, row):
    primary = EW_SAMPLES[row["sample"]]
    filename = metadata["input_file"]
    if (metadata["sample"] != row["sample"] or not filename.startswith("/store/mc/")
            or "/" + primary + "_" not in filename or "-phantom-pythia8/" not in filename):
        raise ValueError("LHE cross-feed veto input provenance does not match the configured EW source")


def should_veto(result):
    if result["status"] == "UNAVAILABLE":
        raise ValueError("Cannot apply LHE cross-feed veto: " + result["reason"])
    if result["status"] not in ("MATCH", "NO_MATCH"):
        raise ValueError("Unknown LHE cross-feed classification")
    return result["status"] == "MATCH"
