"""python tests/test_residual.py — القوة المتبقية للذهب (المرحلة 5 من خطة «الرصد المبكر»)، ببيانات اصطناعية فقط.
الحساب في أي يوم لا يستعمل ما بعده، والانحدار يسترجع معاملات معروفة، واختبار الاستمرار والانعكاس متكافئ:
ميل الذهب العام لا يصنع «استمرارًا»، والحكم يحتاج النصفين وتصحيح Holm."""
import datetime as dt
import inspect
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import fetch_gold as F

fails = 0


def check(name, cond, got=None):
    global fails
    if not cond:
        fails += 1
        print("FAIL", name, "" if got is None else got)


def days(n, start=dt.date(2020, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def market(n, seed, b1=-8.0, b2=-0.5, noise=0.05, drift=0.0, extra=None):
    """Gold made from known coefficients: gold % = b1 x real-yield change + b2 x dollar % + noise + drift (+ extra[i])."""
    rnd, ds = random.Random(seed), days(n)
    gold, ry, dxy = {ds[0]: 2000.0}, {ds[0]: 1.5}, {ds[0]: 100.0}
    for i in range(1, n):
        dy, dd = rnd.gauss(0, 0.04), rnd.gauss(0, 0.4)
        ry[ds[i]] = ry[ds[i - 1]] + dy
        dxy[ds[i]] = dxy[ds[i - 1]] * (1 + dd / 100)
        move = b1 * dy + b2 * dd + rnd.gauss(0, noise) + drift + (extra[i] if extra else 0)
        gold[ds[i]] = gold[ds[i - 1]] * (1 + move / 100)
    return gold, ry, dxy


# 1) the regression recovers known coefficients, and what it explains is nearly all of the move
gold, ry, dxy = market(400, 1)
s = F.residual_series(gold, ry, dxy)
check("series: one row per session after the fitting window", len(s) == 400 - 1 - F.RESID_FIT, len(s))
check("series: coefficients recovered", abs(s[-1][3] + 8) < 0.3 and abs(s[-1][4] + 0.5) < 0.05, s[-1][3:5])
check("series: R2 near 1 when the two drivers explain gold", s[-1][5] > 0.95, s[-1][5])
check("series: the unexplained part is small then", abs(sum(x[1] - x[2] for x in s[-20:])) < 1.5, sum(x[1] - x[2] for x in s[-20:]))
exact = F.residual_series(*market(400, 3, noise=0))
check("series: with no noise R2 is one and nothing is left unexplained", exact[-1][5] > 0.999999 and abs(exact[-1][1] - exact[-1][2]) < 1e-6, exact[-1])

# 2) no look-ahead: cutting the data after any day leaves that day's numbers unchanged
cut = sorted(gold)[300]
trim = lambda series: {k: v for k, v in series.items() if k <= cut}
s_cut = F.residual_series(trim(gold), trim(ry), trim(dxy))
check("no look-ahead: the cut series is a prefix of the full one", s_cut == s[:len(s_cut)] and s_cut[-1][0] == cut, (len(s_cut), s_cut[-1][0]))
full, short = F.residual_strength(gold, ry, dxy), F.residual_strength(trim(gold), trim(ry), trim(dxy))
again = F.residual_strength({k: v * (3 if k > cut else 1) for k, v in gold.items()}, ry, dxy)   # the future rewritten
check("no look-ahead: as_of is the last shared day", short["as_of"] == cut and full["as_of"] == sorted(gold)[-1])
check("no look-ahead: rewriting later prices does not change an earlier day's row",
      F.residual_series({k: v * (3 if k > cut else 1) for k, v in gold.items()}, ry, dxy)[:len(s_cut)] == s_cut and again is not None)

# the day's own move is not in its own fit: changing only the last day's gold changes that day's move, not its coefficients
last_day = sorted(gold)[-1]
bumped = F.residual_series({**gold, last_day: gold[last_day] * 1.2}, ry, dxy)
check("no look-ahead: a day's coefficients come from the days before it only", bumped[-1][3:] == s[-1][3:] and bumped[-1][1] > s[-1][1] + 15, (bumped[-1], s[-1]))
# a series that stops for a while: the step across the gap is not a session
gap_days = sorted(gold)[200:230]
s_gap = F.residual_series(gold, ry, {k: v for k, v in dxy.items() if k not in gap_days})
check("gap: the step across a break in a series is dropped", sorted(gold)[230] not in [x[0] for x in s_gap] and sorted(gold)[231] in [x[0] for x in s_gap]
      and len(s_gap) == len(s) - 31, (len(s_gap), len(s)))
try:
    F.residual_strength({**gold, last_day: float("nan")}, ry, dxy)
    check("corrupt price: NaN is refused, not written", False)
except ValueError:
    pass

# 3) the display pack: three windows, R2 beside the number, coefficient stability, tagged as an indicator
check("pack: windows 5, 20 and 60", list(full["sums"]) == ["5", "20", "60"])
ds_all = sorted(gold)
for n in (5, 20, 60):                                # against a separate sum of the daily moves, not the function's own fields
    own = sum((gold[b] / gold[a] - 1) * 100 for a, b in zip(ds_all[-n - 1:], ds_all[-n:]))
    check(f"pack: gold's move over {n} sessions is the sum of its last {n} daily moves", abs(full["sums"][str(n)]["gold_pct"] - own) < 0.006
          and full["sums"][str(n)]["from"] == ds_all[-n], (full["sums"][str(n)], own))
rng = lambda part, k: [round(min(x[k] for x in part), 2), round(max(x[k] for x in part), 2)]
check("pack: R2 is the last day's, and the ranges cover 60 sessions", full["r2"] == round(s[-1][5], 2) and full["betas_range_60d"] == {"real_yield": rng(s[-60:], 3), "dollar": rng(s[-60:], 4)}
      and full["r2_range_60d"] == rng(s[-60:], 5) and rng(s[-60:], 3) != rng(s[-20:], 3), (full["betas_range_60d"], rng(s[-20:], 3)))
check("pack: an indicator with no interpretation fields", full["kind"] == "indicator" and not {"reading", "note", "cause", "why"} & set(full))
check("pack: too little history gives nothing", F.residual_strength(*market(F.RESID_FIT + 30, 2)) is None)

# 4) the test, on series built by hand: (date, gold %, explained %, b1, b2, r2) and a gold path
N, BLOCK = 3000, 20
def crafted(rule, seed=7, drift=0.0, n=N):
    """Unexplained moves come in blocks of 20 sessions; `rule(block sign, rnd)` sets the sign of the next block."""
    rnd, ds = random.Random(seed), days(n)
    series, gold, price, sign = [], {}, 2000.0, 1
    for i, d in enumerate(ds):
        if i % BLOCK == 0:
            sign = rule(sign, rnd)
        resid = sign * 0.3
        price *= 1 + (resid + drift) / 100
        gold[d] = price
        series.append((d, resid, 0.0, 0.0, 0.0, 0.0))
    return series, gold


momentum = crafted(lambda sign, rnd: sign if rnd.random() < 0.85 else -sign)
flip = crafted(lambda sign, rnd: -sign if rnd.random() < 0.85 else sign)
noise = crafted(lambda sign, rnd: rnd.choice((1, -1)), seed=1)
t_mom, t_flip, t_noise = (F.residual_test(*x) for x in (momentum, flip, noise))
check("test: persistent unexplained moves read as continuation in the 20-session window", t_mom["20"]["verdict"] == "continuation" and t_mom["20"]["balanced_accuracy"] > 0.7, t_mom["20"])
check("test: alternating ones read as reversal", t_flip["20"]["verdict"] == "reversal" and t_flip["20"]["balanced_accuracy"] < 0.3, t_flip["20"])
# unrelated signals: over 2000 random histories, a verdict in either window must stay near the 5% the test allows
# (the unpooled standard error gave 132 of these 2000 before the entry lag was added, and fails this check)
false_alarms = sum(any(v["verdict"] != "none" for v in F.residual_test(*crafted(lambda sign, rnd: rnd.choice((1, -1)), seed=1000 + k)).values()) for k in range(2000))
check("test: unrelated signals give a verdict in about 5% of histories, not more", 60 < false_alarms < 110, false_alarms)
check("test: both windows reported with count, base rate, interval, halves and both p-values",
      all({"n", "n_up", "gold_up_rate", "balanced_accuracy", "ci95", "halves", "p", "p_holm", "since", "until", "verdict"} <= set(v) for v in t_noise.values()), t_noise)
check("test: Holm never lowers a p-value, and the smaller one is doubled", all(v["p_holm"] >= v["p"] for v in t_noise.values())
      and abs(min(v["p_holm"] for v in t_noise.values()) - min(1, 2 * min(v["p"] for v in t_noise.values()))) < 2e-4, t_noise)
check("test: the interval surrounds the estimate", all(v["ci95"][0] <= v["balanced_accuracy"] <= v["ci95"][1] for v in t_noise.values()))
# one observation per whole window: signals do not overlap, so the 60-session window has a third of the observations
check("sampling: one observation per window", t_noise["20"]["n"] == len(range(59, N - 10, 20)) and t_noise["60"]["n"] == len(range(59, N - 10, 60)),
      (t_noise["20"]["n"], t_noise["60"]["n"]))

# 5) symmetric: a strong upward drift with unrelated signals must not read as continuation
drifting = crafted(lambda sign, rnd: rnd.choice((1, -1)), seed=11, drift=0.35)   # gold rises every single day
t_drift = F.residual_test(*drifting)["20"]
check("symmetry: gold rose after every observation", t_drift["gold_up_rate"] == 1.0, t_drift)
check("symmetry: yet the verdict is none and the balanced accuracy is one half", t_drift["verdict"] == "none" and t_drift["balanced_accuracy"] == 0.5, t_drift)

# 6) both halves must agree: continuation in the first half only is not a verdict, however significant the whole
first_half, second_half = crafted(lambda sign, rnd: sign if rnd.random() < 0.95 else -sign, seed=3), crafted(lambda sign, rnd: -sign if rnd.random() < 0.62 else sign, seed=5)
cut_at = 59 + 1 + 20 * (len(range(59, N - 10, 20)) // 2 - 1) + 20      # a block boundary at the middle observation
mixed_series, price, mixed_gold = first_half[0][:cut_at] + second_half[0][cut_at:], 2000.0, {}
for d, resid, *_ in mixed_series:
    price *= 1 + resid / 100
    mixed_gold[d] = price
t_mixed = F.residual_test(mixed_series, mixed_gold)["20"]
check("halves: opposite halves give no verdict although the whole sample is significant",
      t_mixed["halves"][0] > 0.5 > t_mixed["halves"][1] and t_mixed["p_holm"] < 0.05 and t_mixed["verdict"] == "none", t_mixed)
few = F.residual_test(momentum[0][:100], momentum[1])["20"]
check("test: too little data says so instead of a number", few["verdict"] == "none" and few.get("why") == "too_few" and "balanced_accuracy" not in few, few)

# the signal is the unexplained part, not gold's move: the same history with a large explained part gives the same result
with_explained = [(d, move + 1.0, 1.0, 0.0, 0.0, 0.0) for d, move, *_ in momentum[0]]
check("test: the signal is the unexplained part, not gold's move", F.residual_test(with_explained, momentum[1]) == t_mom)

# 7) one forward move, tested alone. Entry is the close of the session after the signal day (the day's yield is not known
#    at its close); the exit is the first close on or after 14 calendar days from entry; the last stored day is not a close
wd = days(40)                                        # weekdays from Wednesday 1 January 2020
def one(exit_day, exit_price, drop=(), keep=40, day_price=100.0):
    dates = [d for d in wd[:keep] if d not in drop]
    return F.forward_move(dates, {**{d: 100.0 for d in dates}, wd[0]: day_price, exit_day: exit_price}, wd[0], 1, 14)
check("forward move: entry on Thursday 2 January exits on Thursday 16 January exactly", wd[1] == "2020-01-02" and one("2020-01-16", 101) is True and one("2020-01-16", 99) is False
      and one("2020-01-17", 101) is None and one("2020-01-15", 101) is None)
check("forward move: over a holiday week the exit is by the calendar, not the tenth session", one("2020-01-20", 101, drop=("2020-01-13", "2020-01-14", "2020-01-15", "2020-01-16", "2020-01-17")) is True)
check("forward move: entry is the next session's close, not the signal day's", one("2020-01-16", 99, day_price=50.0) is False)
check("forward move: the last stored day is not used as a close", one("2020-01-16", 101, keep=12) is None and one("2020-01-16", 101, keep=13) is True and wd[11] == "2020-01-16")

# the statistics, on tables built by hand: (signals up, of which gold rose, signals down, of which gold fell)
def table(up_sig, up_rise, dn_sig, dn_fall, seed=0):
    obs = [(True, i < up_rise, "d") for i in range(up_sig)] + [(False, i >= dn_fall, "d") for i in range(dn_sig)]
    random.Random(seed).shuffle(obs)
    return obs
A = table(100, 60, 100, 60)
ra = F.direction_test({"a": A}, 0.05, 30)["a"]
check("statistics: balanced accuracy, its 95% interval and the pooled p-value", (ra["balanced_accuracy"], ra["ci95"], ra["p"], ra["p_holm"]) == (0.6, [0.532, 0.668], 0.0047, 0.0047), ra)
check("Holm: a registered test that could not be computed still counts", F.direction_test({"a": A, "b": []}, 0.05, 30)["a"]["p_holm"] == 0.0094)
rm = F.direction_test({"a": table(100, 58, 100, 58), "b": table(100, 58, 100, 57)}, 0.05, 30)
check("Holm: the larger p-value is never adjusted below the smaller one's adjustment", rm["a"]["p"] < rm["b"]["p"] < rm["a"]["p_holm"] == rm["b"]["p_holm"], rm)
tiny = [(True, True, "d"), (False, False, "d")] * 2
check("minimum count: four perfect observations are not a verdict", F.direction_test({"a": tiny}, 0.05, 30)["a"] == {"n": 4, "verdict": "none", "why": "too_few"}
      and "why" in F.direction_test({"a": table(15, 12, 14, 11)}, 0.05, 30)["a"] and "balanced_accuracy" in F.direction_test({"a": table(15, 12, 15, 12)}, 0.05, 30)["a"])
check("statistics: the interval stays inside zero and one", F.direction_test({"a": table(20, 20, 20, 19)}, 0.05, 30)["a"]["ci95"][1] == 1.0)

ser, g = momentum
jumped, factor = {}, 1.0
for i, (d, *_) in enumerate(ser):                    # gold jumps 50% on each of the three sessions after every signal day
    if i >= 60 and (i - 60) % 20 in (0, 1, 2):
        factor *= 1.5
    jumped[d] = g[d] * factor
strip = lambda r: {k: v for k, v in r.items() if k not in ("since", "until")}
check("entry: the moves up to the third session after the signal day are not part of the outcome", strip(F.residual_test(ser, jumped)["20"]) == strip(t_mom["20"])
      and F.residual_test(ser, jumped)["20"]["gold_up_rate"] < 0.9, F.residual_test(ser, jumped)["20"])
# an observation whose forward window has not closed yet is left out, not scored against the last price
check("forward window: an unfinished one is not scored", F.residual_test(ser[:80], {k: v for k, v in g.items() if k <= ser[79][0]})["20"]["n"] ==
      F.residual_test(ser[:80], g)["20"]["n"] - 1, (F.residual_test(ser[:80], {k: v for k, v in g.items() if k <= ser[79][0]})["20"], F.residual_test(ser[:80], g)["20"]))

# 8) research display only: nothing of it in the report pack, and the spec is fixed in code
import json
check("wiring: not sent to the AI report", "ZZMARK" not in json.dumps(F.ai_digest({"residual_strength": {"marker": "ZZMARK"}}), default=str)
      and "residual" not in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai_pipeline.py"), encoding="utf-8").read())
check("spec: the registered values", (F.RESID_FIT, F.RESID_SUMS, F.RESID_TEST["windows"], F.RESID_TEST["ahead_days"], F.RESID_TEST["entry_lag"], F.RESID_TEST["alpha"], F.RESID_TEST["min_n"]) == (120, (5, 20, 60), (20, 60), 14, 3, 0.05, 30) and "step" not in F.RESID_TEST)
check("existing measure: the shared regression still serves correlation_pack", "betas = _ols2" in inspect.getsource(F.correlation_pack))

print(f"{fails} failure(s)")
sys.exit(1 if fails else 0)
