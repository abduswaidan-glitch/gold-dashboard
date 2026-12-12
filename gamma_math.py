"""Research estimates per GLD share. Times in years, carry/rates continuous.
Dollar exposures are delta hedge notionals for a local 1% move, not P&L.
"""

import math
from collections import defaultdict

CDF = lambda x: 0.5 * math.erfc(-x / math.sqrt(2))


def greeks(s, k, t, v, r, q, side):
    if (
        side not in ("C", "P")
        or min(s, k, t, v) <= 0
        or not all(map(math.isfinite, (s, k, t, v, r, q)))
    ):
        raise ValueError("invalid option")
    sign = 1 if side == "C" else -1
    z = v * math.sqrt(t)
    a = (math.log(s / k) + (r - q) * t) / z + z / 2
    b = a - z
    disc = math.exp(-q * t)
    pv = k * math.exp(-r * t)
    density = disc * math.exp(-a * a / 2) / math.sqrt(2 * math.pi)
    delta = sign * disc * CDF(sign * a)
    price = s * delta - sign * pv * CDF(sign * b)
    return dict(
        price=price,
        delta=delta,
        gamma=density / (s * z),
        vega=s * density * math.sqrt(t) / 100,
        theta=(
            -s * density * v / (2 * math.sqrt(t))
            + q * s * delta
            - sign * r * pv * CDF(sign * b)
        )
        / 365,
        vanna=-density * b / v,
        charm=(q * delta - density * ((r - q) / z - b / (2 * t))) / 365,
    )


def implied(mid, s, k, t, r, q, side):
    lo, hi = 0.0001, 5.0
    value = lambda v: greeks(s, k, t, v, r, q, side)["price"]
    if not value(lo) + 1e-8 < mid < value(hi) - 1e-8:
        return None
    for _ in range(34):
        x = (lo + hi) / 2
        if value(x) < mid:
            lo = x
        else:
            hi = x
    return (lo + hi) / 2


def american(s, k, t, v, r, q, side, n=160):
    """CRR early exercise, second-step delta slopes for gamma."""
    if n < 3 or side not in ("C", "P") or min(s, k, t, v) <= 0:
        raise ValueError("invalid tree")
    h = t / n
    u = math.exp(v * math.sqrt(h))
    p = (math.exp((r - q) * h) - 1 / u) / (u - 1 / u)
    if not 0 < p < 1:
        return None
    sign = 1 if side == "C" else -1
    discount = math.exp(-r * h)
    values = [max(sign * (s * u ** (2 * j - n) - k), 0) for j in range(n + 1)]
    for i in range(n - 1, -1, -1):
        values = [
            max(
                sign * (s * u ** (2 * j - i) - k),
                discount * ((1 - p) * values[j] + p * values[j + 1]),
            )
            for j in range(i + 1)
        ]
        if i == 2:
            high = (values[2] - values[1]) / (s * (u * u - 1))
            low = (values[1] - values[0]) / (s * (1 - 1 / u**2))
            gamma = 2 * (high - low) / (s * (u * u - u**-2))
    return dict(price=values[0], gamma=gamma)


def bucket(days):
    return next(
        label
        for bound, label in [
            (0, "0"),
            (3, "1–3"),
            (7, "4–7"),
            (14, "8–14"),
            (30, "15–30"),
            (60, "31–60"),
            (90, "61–90"),
            (math.inf, "91+"),
        ]
        if days <= bound
    )


def curve(rows, s, r, q, scale=1):
    # Fixed strike IV. Reprice the whole portfolio at every node, not cumulative strikes.
    parts = []
    for x in rows:
        t = x["t"]
        z = x["iv"] * scale * math.sqrt(t)
        parts.append(
            (
                math.log(x["k"]) - (r - q) * t - z * z / 2,
                z,
                (1 if x["side"] == "C" else -1) * x["oi"] * math.exp(-q * t) / z,
            )
        )

    def at(price):
        y = math.log(price)
        return (
            price
            / math.sqrt(2 * math.pi)
            * math.fsum(w * math.exp(-0.5 * ((y - b) / z) ** 2) for b, z, w in parts)
        )

    grid = sorted(
        set(
            [s * (1 + i / 500) for i in range(-50, 51)]
            + [x["k"] for x in rows if 0.9 * s < x["k"] < 1.1 * s and x["days"] <= 1]
        )
    )
    points = [(price, at(price)) for price in grid]
    roots = []
    previous = None
    for price, g in points:
        if not g:
            continue
        if previous and (previous[1] > 0) != (g > 0):
            a, b = previous[0], price
            for _ in range(18):
                m = (a + b) / 2
                if (at(m) > 0) == (g > 0):
                    b = m
                else:
                    a = m
            roots.append([round((a + b) / 2, 3), "up" if g > 0 else "down"])
        previous = price, g
    return roots, [[round(p, 3), round(g)] for p, g in points]


def summarize(rows, s, r, q):
    if not rows:
        return None
    levels = defaultdict(lambda: [0.0, 0.0])
    for x in rows:
        levels[x["k"]][int(x["side"] == "P")] += (
            x["gamma"] * x["oi"] * s * s
        )  # standard 100 x .01
    calls, puts = map(sum, zip(*levels.values()))

    def wall(i):
        candidates = sorted(
            (
                (v[i], k)
                for k, v in levels.items()
                if v[i] > 0 and (k >= s if i == 0 else k <= s)
            ),
            reverse=True,
        )
        return [
            dict(strike=k, usd=round(v), share=v / (calls, puts)[i])
            for v, k in candidates[:3]
        ]

    roots, profile = curve(rows, s, r, q)
    return dict(
        gross=round(calls + puts),
        net=round(calls - puts),
        reverse=round(puts - calls),
        calls=wall(0),
        puts=wall(1),
        roots=roots,
        profile=profile,
        iv_down=curve(rows, s, r, q, 0.9)[0],
        iv_up=curve(rows, s, r, q, 1.1)[0],
        strikes=[
            [k, round(a), round(b)]
            for k, (a, b) in sorted(levels.items())
            if 0.90 * s <= k <= 1.10 * s and a + b > 0
        ],
    )
