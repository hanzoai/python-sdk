"""Exact McNemar power and the items a design needs; mirrors ``src/receipt/power.rs``.

Discordant pairs m ~ Bin(n, d); each is baseline-only with probability b/d; the exact two-sided
test at alpha 0.05 rejects when the smaller side is at most kcrit(m). Power is computed on the
registered effect and discordance, never the observed ones, and must hold for the next ten sizes.
"""

from __future__ import annotations

import math

_ALPHA_HALF = 0.025


def _log_factorials(n: int) -> list[float]:
    t = [0.0] * (n + 1)
    for i in range(1, n + 1):
        t[i] = t[i - 1] + math.log(i)
    return t


def _pmf(lf: list[float], k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 1.0 if k == 0 else 0.0
    if p >= 1.0:
        return 1.0 if k == n else 0.0
    return math.exp(lf[n] - lf[k] - lf[n - k] + k * math.log(p) + (n - k) * math.log(1.0 - p))


def _kcrit(lf: list[float], m: int) -> int:
    cum, k = 0.0, -1
    for i in range(m + 1):
        cum += _pmf(lf, i, m, 0.5)
        if cum <= _ALPHA_HALF:
            k = i
        else:
            break
    return k


def power_ppm(n: int, delta_ppt: int, d_ppm: int) -> int:
    d, delta = d_ppm / 1e6, delta_ppt / 100.0
    b = (d - delta) / 2.0
    if n == 0 or d <= 0.0 or b < 0.0:
        return 0
    q = b / d
    lf = _log_factorials(n)
    mu, sd = n * d, math.sqrt(n * d * (1.0 - d)) + 1.0
    lo, hi = int(max(mu - 6.0 * sd, 0.0)), min(int(mu + 6.0 * sd) + 1, n)
    total = 0.0
    for m in range(lo, hi + 1):
        k = _kcrit(lf, m)
        if k < 0:
            continue
        tail = sum(_pmf(lf, x, m, q) for x in range(k + 1)) + sum(_pmf(lf, x, m, q) for x in range(m - k, m + 1))
        total += _pmf(lf, m, n, d) * tail
    return int(min(math.floor(total * 1e6), 1e6))


def _probit(p: float) -> float:
    a = [-3.969683028665376e1, 2.209460984245205e2, -2.759285104469687e2, 1.383577518672690e2, -3.066479806614716e1, 2.506628277459239]
    b = [-5.447609879822406e1, 1.615858368580409e2, -1.556989798598866e2, 6.680131188771972e1, -1.328068155288572e1]
    c = [-7.784894002430293e-3, -3.223964580411365e-1, -2.400758277161838, -2.549732539343734, 4.374664141464968, 2.938163982698783]
    dd = [7.784695709041462e-3, 3.224671290700398e-1, 2.445134137142996, 3.754408661907416]
    if p < 0.02425:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((dd[0] * q + dd[1]) * q + dd[2]) * q + dd[3]) * q + 1.0)
    if p <= 1.0 - 0.02425:
        q = p - 0.5
        r = q * q
        return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
    return -_probit(1.0 - p)


def n_required(delta_ppt: int, d_ppm: int, target_ppm: int) -> int | None:
    d, delta = d_ppm / 1e6, delta_ppt / 100.0
    if delta <= 0.0 or d < delta or target_ppm <= 0 or target_ppm >= 1_000_000:
        return None
    z, zb = 1.959963984540054, _probit(target_ppm / 1e6)
    n0 = ((z * math.sqrt(d) + zb * math.sqrt(max(d - delta * delta, 1e-9))) / delta) ** 2
    start, run = max(int(0.5 * n0), 10), 0
    for n in range(start, 5001):
        if power_ppm(n, delta_ppt, d_ppm) >= target_ppm:
            run += 1
            if run == 11:
                return n - 10
        else:
            run = 0
    return None
