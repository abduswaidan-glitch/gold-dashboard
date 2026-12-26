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


# Robustness of the levels (phase 7 of the early-signals plan). Each test changes one input and recomputes the level.
TOL = 0.01  # a level holds when the test leaves it within 1% of spot
HOLD = 0.8  # share of its tests a level must hold to be called stable
LOST = 0.1  # share of open interest with no usable volatility above which every level is unknown
SHIFTS = [("s-2", 0.98), ("s-1", 0.99), ("s-0.5", 0.995), ("s+0.5", 1.005), ("s+1", 1.01), ("s+2", 1.02)]
SCALES = [("iv-20", 0.8), ("iv-10", 0.9), ("iv+10", 1.1), ("iv+20", 1.2)]


def _walls(rows, s, r, q, at=None, scale=1):
    """Largest call strike at or above spot and largest put strike at or below it, with gamma taken at
    price `at` and volatility x `scale`. The side of spot stays the measured one: the test asks whether
    the same strike still leads when an input is a little off, not whether spot has crossed it."""
    at = at or s
    levels = defaultdict(lambda: [0.0, 0.0])
    for x in rows:
        z = x["iv"] * scale * math.sqrt(x["t"])
        a = (math.log(at / x["k"]) + (r - q) * x["t"]) / z + z / 2
        levels[x["k"]][x["side"] == "P"] += x["oi"] * math.exp(-q * x["t"] - a * a / 2) / (at * z)
    return [
        max(((v[i], k) for k, v in levels.items() if v[i] > 0 and (k >= s if i == 0 else k <= s)), default=(0, None))[1]
        for i in (0, 1)
    ], levels


def verdict(failed, n):
    """Fragile: the level falls with its own largest strike, or holds in under HOLD of its tests."""
    return "fragile" if "top1" in failed or n - len(failed) < HOLD * n else "stable"


def robustness(rows, missing, s, r, q, values):
    """How many one-input changes each level survives. A count of tests, never a probability.
    `missing`: contracts with open interest and no usable quote, as dict(k, t, oi, side, days)."""
    gap = TOL * s
    same = lambda a, b: a is not None and b is not None and abs(a - b) <= gap
    zero_of = lambda roots, ref: min((p for p, _ in roots), key=lambda p: abs(p - ref), default=None)
    base = [
        values["calls"][0]["strike"] if values["calls"] else None,
        values["puts"][0]["strike"] if values["puts"] else None,
        zero_of(values["roots"], s),
    ]
    first = min(x["days"] for x in rows)
    later = [x for x in rows if x["days"] > first]
    levels = _walls(rows, s, r, q)[1]
    gross = sorted(levels, key=lambda k: sum(levels[k]), reverse=True)[:3]
    held = [{}, {}, {}]  # test -> held, for the call wall, the put wall and zero gamma
    for key, f in SHIFTS:  # zero gamma has no price test: its curve is already repriced at every price
        w = _walls(rows, s, r, q, at=s * f)[0]
        for i in (0, 1):
            held[i][key] = same(w[i], base[i])
    for key, f in SCALES:
        w = _walls(rows, s, r, q, scale=f)[0]
        for i in (0, 1):
            held[i][key] = same(w[i], base[i])
        roots = values["iv_down"] if f == 0.9 else values["iv_up"] if f == 1.1 else curve(rows, s, r, q, f)[0]
        held[2][key] = same(zero_of(roots, base[2] or s), base[2])
    if later:  # a single expiry has no nearest one to drop
        w = _walls(later, s, r, q)[0]
        for i in (0, 1):
            held[i]["near"] = same(w[i], base[i])
        held[2]["near"] = same(zero_of(curve(later, s, r, q)[0], base[2] or s), base[2])
    # "Largest" is the level's own: a wall loses its strike, then the three largest strikes of its side;
    # zero gamma loses the strikes with the largest gross gamma. Dropping three that leaves nothing is no test.
    for i, side in ((0, "C"), (1, "P")):
        top = [x["strike"] for x in values["calls" if i == 0 else "puts"]]
        for key, n in (("top1", 1), ("top3", 3)):
            w = _walls([x for x in rows if not (x["side"] == side and x["k"] in top[:n])], s, r, q)[0][i]
            if w is not None or n == 1:
                held[i][key] = same(w, base[i])
    for key, n in (("top1", 1), ("top3", 3)):
        rest = [x for x in rows if x["k"] not in gross[:n]]
        if rest or n == 1:
            held[2][key] = bool(rest) and same(zero_of(curve(rest, s, r, q)[0], base[2] or s), base[2])
    # A contract with open interest and no usable quote is unknown, not zero: price it with the volatility of the
    # nearest strike of its own expiry and see whether the level would move. No such strike: the contract is lost.
    by = defaultdict(list)
    for x in rows:
        by[x["days"]].append(x)
    filled, lost = [], 0
    for x in missing:
        if by[x["days"]]:
            near = min(by[x["days"]], key=lambda y: (abs(y["k"] - x["k"]), y["side"] != x["side"]))
            filled.append({**x, "iv": near["iv"]})
        else:
            lost += x["oi"]
    moved = [False] * 3
    if filled:  # a level the priced contracts do not show at all counts as moved when the filled ones create it
        new = _walls(rows + filled, s, r, q)[0] + [zero_of(curve(rows + filled, s, r, q)[0], base[2] or s)]
        moved = [b is not None if a is None else not same(a, b) for a, b in zip(base, new)]
    total = sum(x["oi"] for x in rows) + sum(x["oi"] for x in missing)
    blind = lost > LOST * total
    out = {}
    for i, name in enumerate(("call", "put", "zero")):
        if base[i] is None:  # no level among the priced contracts: unknown if the unpriced ones could hold one
            out[name] = dict(level=None, held=0, of=0, failed=[], status="unknown") if blind or moved[i] else None
            continue
        failed = [k for k, ok in held[i].items() if not ok]
        n = len(held[i])
        out[name] = dict(
            level=base[i],
            held=n - len(failed),
            of=n,
            failed=failed,
            status="unknown" if blind or moved[i] else verdict(failed, n),
        )
    sizes = sorted((x["gamma"] * x["oi"] for x in rows), reverse=True)
    return dict(
        **out,
        tol=TOL,
        top5=sum(sizes[:5]) / sum(sizes) if sum(sizes) else None,  # share of gross gamma in the five largest contracts
        missing_oi=sum(x["oi"] for x in missing),
        lost_oi=lost,
    )
