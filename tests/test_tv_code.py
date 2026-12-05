"""python tests/test_tv_code.py — سطر TradingView بعد الدليل 2.1.

1) tv_code يحمل الحقائق والمثبت فقط: أرقام GEX، ونطاقات σ، وMA200، والنظام، والميزة. لا مناطق ولا نظام Gamma،
   ولا VP ولا القمم/القيعان ولا MA50.
2) المؤشر القديم لا يتعطل: منطق القراءة في tradingview/gold_levels.pine (اختيار أحدث سطر GFL2، والسطر 109، وخريطة
   المناطق، والمستويات، والمناطق في السطر 154، وخانة Gamma في الجدول) منقول هنا سطرًا بسطر. السطر الجديد يُقرأ
   (ok)، وكل مستوى رقم، ولا منطقة تُرسم، وGamma «—». يُجرَّب بطريقتي تقسيم: تُبقي الحقول الفارغة أو تحذفها.
   وللتحقق من المحاكاة نفسها: السطر القديم بمناطقه يرسم مناطق.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.argv = sys.argv[:1]
import fetch_gold as F  # noqa: E402

FAILS = []


def check(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


def tonumber(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def pine_read(code, keep_empty=True):
    """منطق gold_levels.pine (الأسطر 97-182 و195-205)، بلا رسم: يعيد ما كان سيُرسم."""
    split = (lambda s, d: s.split(d)) if keep_empty else (lambda s, d: [x for x in s.split(d) if x != ""])
    best, best_d = "", -1.0
    for seg in split(code, "GFL2|"):
        t = seg.strip()
        if len(t) > 10:
            dn = tonumber(split(t, "|")[0].replace("-", ""))
            if dn is not None and dn > best_d:
                best_d, best = dn, "GFL2|" + t
    parts = split(best, "|")
    ok = len(parts) >= 6 and parts[0] == "GFL2"                          # السطر 109
    out = {"ok": ok, "levels": [], "zones": [], "gamma": None, "parts": parts}
    if not ok:
        return out
    zone_of = {}
    if len(parts) >= 7 and len(parts[6]) > 0:
        for z in split(parts[6], ","):
            zf = split(z, ":")
            if len(zf) >= 5:
                zm = split(zf[4], "+")
                zid0 = zf[5] if len(zf) >= 6 else (zm[0] if zm and zm[0][:1] == "Z" and zm[0][1:].isdigit() else "")
                for m in zm if zid0 else []:
                    if m != zid0:
                        zone_of[m] = zid0
    for t in split(parts[5], ";"):
        kv = split(t, "=")
        if len(kv) == 2:
            vs = split(kv[1], "@")
            v = tonumber(vs[0])
            if v is not None:
                out["levels"].append((kv[0], v, vs[1] if len(vs) == 2 else zone_of.get(kv[0], "—")))
    if len(parts) >= 7 and len(parts[6]) > 0:                            # السطر 154
        for z in split(parts[6], ","):
            f = split(z, ":")
            if len(f) >= 5:
                rng = split(f[0], "-")
                if len(rng) == 2 and tonumber(rng[0]) is not None and tonumber(rng[1]) is not None:
                    out["zones"].append(z)
    gm = parts[4]
    out["gamma"] = "موجبة" if gm == "pos" else "سالبة" if gm == "neg" else "—"
    return out


def sample_df():
    levels = [{"id": k, "v": 1000.0 + i * 10} for i, k in enumerate(F.TV_KEYS)] + [{"id": "close", "v": 1500.0}]
    return {"asof": "2026-12-03", "regime": "down", "signal": "long_edge", "levels": levels,
            "gex": {"regime": "negative", "basis": "live", "market": {"session": "2026-12-03", "phase": "closed"}},
            "zones": [{"id": "Z1", "lo": 1000.0, "hi": 1010.0, "score": 3, "role": "support", "members": ["pdh", "vp_poc"]}]}


def main():
    df = sample_df()
    code, picked = F.tv_code(df, {"latest": {"focus": {"asof": "2026-12-03", "zones": [{"zone": "Z1", "why": "x"}]}}})
    parts = code.split("|")
    keys = [t.split("=")[0] for t in parts[5].split(";")]
    allowed = {F.TV_KEYS[i] for i in F.TV_LINE_IDS}
    check(parts[0] == "GFL2" and len(parts) == 10, f"GFL2 header, 10 fields ({len(parts)})")
    check(set(keys) == allowed, f"levels are exactly GEX numbers, σ bands and MA200 ({sorted(set(keys) ^ allowed)})")
    check(not {"PDH", "PDL", "PWH", "PWL", "POC", "VAH", "VAL", "WPOC", "SP", "MA50"} & set(keys), "no VP, prior highs/lows or MA50")
    check(parts[4] == "na", f"no Gamma regime ({parts[4]})")
    check(parts[6] == "none" and ":" not in parts[6], f"no zones ({parts[6]})")
    check(parts[2] == "down" and parts[3] == "long", "MA200 regime and edge kept")
    check(picked == [], "no Claude-picked zones")
    for keep in (True, False):
        r = pine_read("GFL2|2026-11-01|up|none|pos|ZG=1.0|1-2:3:S:0:Z1+PDH\n" + code, keep_empty=keep)
        tag = "keeps empty fields" if keep else "drops empty fields"
        check(r["ok"], f"old indicator reads the new line ({tag})")
        check(r["parts"][1] == "2026-12-03", f"old indicator picks the newest line ({tag})")
        check(len(r["levels"]) == len(allowed) and all(z == "—" for _, _, z in r["levels"]), f"every level parsed as a number, no zone tag ({tag})")
        check(r["zones"] == [], f"no zone drawn ({tag})")
        check(r["gamma"] == "—", f"Gamma cell shows — ({tag})")
    old = pine_read("GFL2|2026-11-01|up|none|pos|ZG=1.0;PDH=2.0|1-2:3:S:0:Z1+PDH,3-4:2:R:1:Z2+ZG")
    check(old["ok"] and len(old["zones"]) == 2 and old["gamma"] == "موجبة", "simulator check: an old line with zones draws zones")
    print(f"\n{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
