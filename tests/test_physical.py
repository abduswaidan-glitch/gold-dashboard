"""اختبارات السوق الفعلي المتزامن (11 ديسمبر 2026) ببيانات اصطناعية بلا شبكة.
فرق COMEX = GC عند 15:00 لندن − LBMA PM؛ علاوة شنغهاي = SHAU بصرف اليوم السابق − (GC عند بدء المزاد − وسيط آخر 5 فروق).
القاعدة التي تحميها: لا شيء في العلاوة يأتي من بعد المزاد، ولا يوم عطلة لندن يصنع فرقًا وهميًا."""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import fetch_gold as F  # noqa: E402

FAILS = []


def check(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


UTC = dt.timezone.utc


def ts(day, hh, mm, tz=UTC):
    return int(dt.datetime.combine(dt.date.fromisoformat(day), dt.time(hh, mm), tz).timestamp())


def bar(t, o, c):
    return (t, float(o), max(o, c), min(o, c), float(c), 0)


# ---------------------------------------------------------------- gc_price_at
m5 = {ts("2026-12-07", 6, 10): bar(ts("2026-12-07", 6, 10), 100, 101)}
h1 = {ts("2026-12-07", 6, 0): bar(ts("2026-12-07", 6, 0), 200, 240),
      ts("2026-12-07", 14, 0): bar(ts("2026-12-07", 14, 0), 300, 310),
      ts("2026-12-07", 15, 0): bar(ts("2026-12-07", 15, 0), 311, 320)}
p, s = F.gc_price_at(ts("2026-12-07", 6, 15), m5, h1)
check((p, s) == (101, "5m"), f"5m bar ending at the instant gives its close ({p}, {s})")
p, s = F.gc_price_at(ts("2026-12-07", 6, 15), {}, h1)
check(abs(p - 210) < 1e-9 and s == "1h", f"inside an hourly bar: linear between open and close at 15 minutes ({p})")
p, s = F.gc_price_at(ts("2026-12-07", 15, 0), {}, h1)
check(p == 310 and s == "1h", f"on the hour: close of the bar that ends there ({p})")
check(F.gc_price_at(ts("2026-12-07", 9, 15), {}, h1) == (None, None), "no bar: no price")

# ---------------------------------------------------------------- synced_efp: London time with DST, holidays dropped
days = ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05", "2026-06-08", "2026-06-09"]
pm = {d: 3000.0 + i for i, d in enumerate(days)}
pm["2026-06-08"] = pm["2026-06-05"]            # عطلة لندن: أرشيف GLD يكرر سعر اليوم السابق
h1 = {}
for i, d in enumerate(days):
    t = ts(d, 15, 0, F.LONDON)                  # 15:00 لندن صيفًا = 14:00 UTC
    h1[t - 3600] = bar(t - 3600, 3010 + i, 3020 + i)
efp = F.synced_efp(pm, {}, h1, "2026-01-01")
check([r[0] for r in efp] == ["2026-06-01", "2026-06-02", "2026-06-03", "2026-06-04", "2026-06-05", "2026-06-09"],
      f"a repeated London price (holiday) is dropped ({[r[0] for r in efp]})")
check(all(r[1] == 20.0 for r in efp), f"GC at 15:00 London in summer is the bar ending 14:00 UTC (spreads {[r[1] for r in efp]})")
check(efp[0][4] == "1h", "the source of each reading is kept")

# ---------------------------------------------------------------- synced_premium
sge = {"2026-06-09": {"pm": 700.0, "am": 690.0}, "2026-06-10": {"am": 705.0}}
fx = {"2026-06-08": 7.0, "2026-06-09": 99.0, "2026-06-10": 99.0}     # صرف اليوم نفسه عبثي: يجب ألا يُستعمل
efp_rows = [r[:] for r in efp] + [["2026-06-09", 9999.0, 0, 0, "1h"]]  # فرق اليوم نفسه عبثي: يجب ألا يُستعمل
h1 = {ts("2026-06-09", 6, 0): bar(ts("2026-06-09", 6, 0), 3100, 3100),
      ts("2026-06-10", 2, 0): bar(ts("2026-06-10", 2, 0), 3200, 3200)}
prem = F.synced_premium(sge, fx, efp_rows, {}, h1, "2026-01-01")
usd = 700 * F.OZ_G / 7.0
check(len(prem) == 2 and abs(prem[0][1] - round(usd - (3100 - 20), 2)) < 0.011,
      f"premium = SHAU at the prior-day rate − (GC at the auction − median prior spread) ({prem[0] if prem else None})")
check(prem[1][4] == "1h-am" and abs(prem[1][2] - round(705 * F.OZ_G / 99.0, 2)) < 0.011,   # صرف اليوم السابق (9 يونيو)
      f"no PM auction: the AM auction at 02:15 UTC is used and marked ({prem[1] if len(prem) > 1 else None})")
# لا شيء بعد المزاد: تغيير سعر GC بعد 06:15 لا يغيّر العلاوة
h1_late = dict(h1)
h1_late[ts("2026-06-09", 7, 0)] = bar(ts("2026-06-09", 7, 0), 1, 1)
h1_late[ts("2026-06-09", 14, 0)] = bar(ts("2026-06-09", 14, 0), 1, 1)
prem2 = F.synced_premium(sge, fx, efp_rows, {}, h1_late, "2026-01-01")
check(prem2[0][1] == prem[0][1], "prices after the auction do not change the premium")
check(F.synced_premium(sge, fx, efp_rows[:2], {}, h1, "2026-01-01") == [],
      "fewer than three prior spreads: no premium (no basis)")

print(f"\n{len(FAILS)} failure(s)" if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
