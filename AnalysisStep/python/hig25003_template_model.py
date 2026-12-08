from __future__ import division

import math

COMPONENT_NAMES = ("SM2", "BKG2", "L2", "Q2", "SM_BKG", "SM_L", "SM_Q", "BKG_L", "BKG_Q", "L_Q")


def component_scalings(kappa, mu=1.):
    if any(math.isnan(value) or math.isinf(value) for value in (kappa, mu)) or mu < 0.:
        raise ValueError("Require finite kappa and nonnegative finite mu")
    linear = float(kappa)
    quadratic = linear * (linear + 2.) / 3.
    strength = math.sqrt(mu)
    return dict(SM2=mu, BKG2=1., L2=mu*linear*linear, Q2=mu*quadratic*quadratic,
                SM_BKG=strength, SM_L=mu*linear, SM_Q=mu*quadratic,
                BKG_L=strength*linear, BKG_Q=strength*quadratic, L_Q=mu*linear*quadratic)


def components_from_tree(tree):
    names = ("T0", "TL", "TL2", "F2", "QF2", "Q2F2", "A0QF", "A0Q2F", "TLQ")
    combined = six_templates(dict((name, float(getattr(tree, "p_Gen_GG_AN_%s_MCFM" % name))) for name in names))
    signal = six_templates(dict((name, float(getattr(tree, "p_Gen_GG_AN_MU_SIG_%s_MCFM" % name))) for name in names))
    values = ten_components(combined, signal, float(tree.p_Gen_GG_AN_MU_BKG_MCFM))
    if any(math.isnan(value) or math.isinf(value) for value in values.values()):
        raise ValueError("Non-finite ten-component source")
    return values


def six_templates(probabilities):
    return dict(T0=probabilities["T0"], TL=probabilities["TL"], TL2=probabilities["TL2"],
                TQ=2. * probabilities["A0QF"] + 2. * probabilities["F2"] - probabilities["A0Q2F"],
                TQ2=2. * probabilities["QF2"] + 2. * probabilities["F2"] - probabilities["Q2F2"],
                TLQ=probabilities["TLQ"])


def ten_components(combined, signal, background):
    linear_signal = signal["TL"] - signal["T0"] - signal["TL2"]
    quadratic_signal = signal["TQ"] - signal["T0"] - signal["TQ2"]
    linear_background = combined["TL"] - combined["T0"] - combined["TL2"] - linear_signal
    quadratic_background = combined["TQ"] - combined["T0"] - combined["TQ2"] - quadratic_signal
    cross = (combined["TLQ"] - combined["T0"] - combined["TL2"] - combined["TQ2"]
             - linear_signal - quadratic_signal - linear_background - quadratic_background)
    return dict(SM2=signal["T0"], BKG2=background, SM_BKG=combined["T0"] - signal["T0"] - background,
                L2=signal["TL2"], Q2=signal["TQ2"], SM_L=linear_signal, BKG_L=linear_background,
                SM_Q=quadratic_signal, BKG_Q=quadratic_background, L_Q=cross)


def six_prediction(templates, kappa):
    linear = float(kappa)
    quadratic = kappa * (kappa + 2.) / 3.
    return ((1. - linear - quadratic + linear * quadratic) * templates["T0"]
            + (linear - linear * quadratic) * templates["TL"]
            + (linear * linear - linear) * templates["TL2"]
            + (quadratic - linear * quadratic) * templates["TQ"]
            + (quadratic * quadratic - quadratic) * templates["TQ2"] + linear * quadratic * templates["TLQ"])


def prediction(components, kappa, mu=1.):
    if not all(math.isfinite(value) if hasattr(math, "isfinite") else not (math.isnan(value) or math.isinf(value))
               for value in (kappa, mu)) or mu < 0.:
        raise ValueError("Require finite kappa and nonnegative finite mu")
    linear = float(kappa)
    quadratic = kappa * (kappa + 2.) / 3.
    signal = (components["SM2"] + linear * components["SM_L"] + quadratic * components["SM_Q"]
              + linear * linear * components["L2"] + quadratic * quadratic * components["Q2"]
              + linear * quadratic * components["L_Q"])
    interference = components["SM_BKG"] + linear * components["BKG_L"] + quadratic * components["BKG_Q"]
    return components["BKG2"] + mu * signal + math.sqrt(mu) * interference
