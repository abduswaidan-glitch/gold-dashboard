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

# 3) the display pack: three windows, R2 beside the number, coefficient stability, tagged as an indicator
check("pack: windows 5, 20 and 60", list(full["sums"]) == ["5", "20", "60"])
check("pack: residual is gold minus explained", all(abs(v["gold_pct"] - v["explained_pct"] - v["residual_pct"]) < 0.011 for v in full["sums"].values()), full["sums"])
check("pack: R2 and the range of the coefficients over 60 sessions", 0 <= full["r2"] <= 1 and full["betas_range_60d"]["real_yield"][0] <= full["betas"]["real_yield"] <= full["betas_range_60d"]["real_yield"][1])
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

# 7) entry is the close of the session after the signal day (the day's yield is not known at its close);
#    the forward window is 14 calendar days from entry, taken from the first session on or after it
ser, g = momentum
d0 = ser[59][0]
target = (dt.date.fromisoformat(d0) + dt.timedelta(days=14)).isoformat()
check("forward window: 14 calendar days is the 10th session after a weekday", sorted(g).index(min(k for k in g if k >= target)) - sorted(g).index(d0) == 10)
jumped, factor = {}, 1.0
for i, (d, *_) in enumerate(ser):                    # gold jumps 50% on the session right after every signal day
    if i >= 60 and (i - 60) % 20 == 0:
        factor *= 1.5
    jumped[d] = g[d] * factor
strip = lambda r: {k: v for k, v in r.items() if k not in ("since", "until")}
check("entry: the move on the session after the signal day is not part of the outcome", strip(F.residual_test(ser, jumped)["20"]) == strip(t_mom["20"])
      and F.residual_test(ser, jumped)["20"]["gold_up_rate"] < 0.9, F.residual_test(ser, jumped)["20"])
# an observation whose forward window has not closed yet is left out, not scored against the last price
check("forward window: an unfinished one is not scored", F.residual_test(ser[:80], {k: v for k, v in g.items() if k <= ser[79][0]})["20"]["n"] ==
      F.residual_test(ser[:80], g)["20"]["n"] - 1, (F.residual_test(ser[:80], {k: v for k, v in g.items() if k <= ser[79][0]})["20"], F.residual_test(ser[:80], g)["20"]))

# 8) research display only: nothing of it in the report pack, and the spec is fixed in code
check("wiring: not sent to the AI report", "residual_strength" not in inspect.getsource(F.ai_digest)
      and "residual" not in open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai_pipeline.py"), encoding="utf-8").read())
check("spec: the registered values", (F.RESID_FIT, F.RESID_SUMS, F.RESID_TEST["windows"], F.RESID_TEST["ahead_days"], F.RESID_TEST["entry_lag"], F.RESID_TEST["alpha"]) == (120, (5, 20, 60), (20, 60), 14, 1, 0.05) and "step" not in F.RESID_TEST)
check("existing measure: the shared regression still serves correlation_pack", "betas = _ols2" in inspect.getsource(F.correlation_pack))

print(f"{fails} failure(s)")
sys.exit(1 if fails else 0)
