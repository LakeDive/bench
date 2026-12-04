"""Summary statistics and A/B comparison with bootstrap confidence intervals."""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Sequence

BOOTSTRAP_SAMPLES = 2000
SEED = 1234
MIN_SAMPLES = 3


def summarize(values: Sequence[float]) -> dict | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return {
        "n": len(vals), "median": statistics.median(vals), "mean": statistics.fmean(vals),
        "min": min(vals), "max": max(vals),
        "stdev": statistics.stdev(vals) if len(vals) > 1 else 0.0,
        "cv": (statistics.stdev(vals) / statistics.fmean(vals)) if len(vals) > 1 and statistics.fmean(vals) else 0.0,
    }


def ratio_ci(base: Sequence[float], head: Sequence[float], level: float = 0.95) -> dict | None:
    """Ratio of medians head/base with a percentile bootstrap interval.

    ratio < 1 means head is faster/smaller. ``significant`` is True when the whole
    interval is on one side of 1.
    """
    b = [v for v in base if v is not None]
    h = [v for v in head if v is not None]
    if not b or not h or statistics.median(b) == 0:
        return None
    point = statistics.median(h) / statistics.median(b)
    if len(b) < MIN_SAMPLES or len(h) < MIN_SAMPLES:
        # too few runs for a meaningful interval
        return {"ratio": point, "low": None, "high": None, "significant": False}
    rng = random.Random(SEED)
    samples = []
    for _ in range(BOOTSTRAP_SAMPLES):
        mb = statistics.median(rng.choices(b, k=len(b)))
        mh = statistics.median(rng.choices(h, k=len(h)))
        if mb > 0:
            samples.append(mh / mb)
    samples.sort()
    lo = samples[int((1 - level) / 2 * len(samples))]
    hi = samples[min(len(samples) - 1, int((1 + level) / 2 * len(samples)))]
    return {"ratio": point, "low": lo, "high": hi, "significant": hi < 1 or lo > 1}


def geomean(values: Sequence[float]) -> float | None:
    vals = [v for v in values if v and v > 0]
    return math.exp(statistics.fmean(math.log(v) for v in vals)) if vals else None



def percentile(sorted_vals: Sequence[float], p: float) -> float | None:
    """Linear-interpolated percentile (p in 0..100) of already sorted values."""
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * p / 100
    lo, hi = math.floor(k), math.ceil(k)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def quantile_ci(sorted_vals: Sequence[float], p: float, level: float = 0.95) -> tuple[float, float] | None:
    """Distribution-free interval of a percentile: the order statistics whose ranks bound n*p/100 at the normal
    approximation of the binomial (exact enough from about 20 values; cheap for 100,000 query events)."""
    n = len(sorted_vals)
    if n < 20:
        return None
    q = p / 100
    z = statistics.NormalDist().inv_cdf((1 + level) / 2)
    half = z * math.sqrt(n * q * (1 - q))
    lo, hi = math.floor(n * q - half) - 1, math.ceil(n * q + half)
    if lo < 0 or hi > n - 1:
        return None   # too few values for this percentile: the interval would be cut at the min or max
    return sorted_vals[lo], sorted_vals[hi]


def latency(values: Sequence[float]) -> dict | None:
    """p50/p90/p95/p99 (with 95% intervals of p50 and p95), mean and max of latencies."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    out = {"n": len(vals), "mean": statistics.fmean(vals), "max": vals[-1]}
    for p in (50, 90, 95, 99):
        out[f"p{p}"] = percentile(vals, p)
    for p in (50, 95):
        ci = quantile_ci(vals, p)
        if ci:
            out[f"p{p}_ci"] = [ci[0], ci[1]]
    return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in out.items()}



def mean_or_none(values: Sequence[float]) -> float | None:
    vals = [v for v in values if v is not None]
    return round(statistics.fmean(vals), 3) if vals else None
