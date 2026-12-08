from __future__ import division

import math


def checked_vectors(templates):
    vectors = [list(values) for values in templates]
    if not vectors or not vectors[0] or any(len(values) != len(vectors[0]) for values in vectors):
        raise ValueError("Require nonempty, consistently binned templates")
    if any(math.isnan(value) or math.isinf(value) for values in vectors for value in values):
        raise ValueError("Non-finite systematic template")
    return vectors


def replica_rms(replicas):
    vectors = checked_vectors(replicas)
    if len(vectors) < 2:
        raise ValueError("At least two MC replicas are required")
    mean = [sum(values) / len(vectors) for values in zip(*vectors)]
    sigma = [math.sqrt(sum((values[index] - mean[index])**2 for values in vectors) / (len(vectors) - 1.))
             for index in range(len(mean))]
    return mean, sigma


def scale_envelope(central, variations):
    required = set(((0.5, 0.5), (0.5, 1.), (1., 0.5), (1., 2.), (2., 1.), (2., 2.)))
    if set(variations) != required:
        raise ValueError("Require the six noncentral seven-point scale variations; exclude opposite directions")
    vectors = checked_vectors([central] + [variations[key] for key in sorted(required)])
    return [min(values) for values in zip(*vectors)], [max(values) for values in zip(*vectors)]
