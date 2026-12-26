"""اختبارات الحزمة الظاهرة: التقديرات المبكرة والارتباطات (الدليل 2.1 البند 9، المادة 11). بلا شبكة وبلا طلب مدفوع.
بيانات اصطناعية ثابتة البذرة، فلا تعتمد على data.json الحي. لا تكتب في المستودع شيئًا.
    python tests/test_estimates.py                 الاختبارات
    python tests/test_estimates.py --fixtures DIR  الاختبارات، ثم data_est.json لاختبار الواجهة (tests/est_ui.js)

ما تثبته:
1) estimates_pack: كل عنصر موسوم بنوعه، وكل تقدير معه آخر رقم رسمي وتاريخه ودقة اتجاهه وn وفترتها وهل هي خارج العينة.
2) أرقام فقط: لا note ولا reading ولا how_to_fill ولا اسما حزمتي النموذج.
3) الرقم الرسمي يحل محل التقدير: حين لا بيانات أحدث من الرسمي، لا تقدير.
4) العزل: فشل الحساب يُبقي الحزمة السابقة ويُبلغ الفشل، ولا يمس بقية data.
4 مكرر) بوابة الأهلية: ما يُعرض تفوّق على «لا تغيير» عند أفقه، ولا تقدير يصل إلى نموذج الحكم (المرحلة 0، 26 ديسمبر 2026).
5) الحارس يكتشف الطفرات: إسقاط الوسم، أو إسقاط n، أو إضافة reading، أو اسم حزمة النموذج في data.json.
6) حزمة التقرير الذكي (ai_digest) لم تتغير: اسماها القديمان ونص تعليماتها باقية (القاعدة 9 في fable.md قائمة).
"""
import datetime as dt
import json
import math
import os
import random
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
import fetch_gold as F            # noqa: E402
import constitution_guard as G    # noqa: E402

FAILS = []


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def bdays(n, end=dt.date(2026, 12, 4)):
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= dt.timedelta(days=1)
    return out[::-1]


def synth():
    """مدخلات اصطناعية بالشكل الذي تقرؤه دوال الحزمة. آخر قيمة رسمية للعائد الحقيقي قبل آخر يوم بجلستين."""
    rnd = random.Random(7)
    days = bdays(1700)
    g, ry, nom, dxy, nq, vix = 2000.0, 1.8, 4.2, 100.0, 15000.0, 16.0
    gold, R, TNX, D, NQ, VX, SI, PL, CL = [], [], {}, [], [], [], {}, {}, {}
    si, pl, cl = 24.0, 950.0, 75.0
    for d in days:
        e1, e2 = rnd.gauss(0, 0.04), rnd.gauss(0, 0.4)
        nom += e1
        ry += 0.9 * e1 + rnd.gauss(0, 0.01)
        dxy *= 1 + e2 / 100
        g *= 1 + (-1.2 * e1 - 0.3 * e2 + rnd.gauss(0, 0.8)) / 100
        nq *= 1 + rnd.gauss(0, 1) / 100
        vix = max(10.0, vix + rnd.gauss(0, 0.5))
        si *= 1 + rnd.gauss(0, 1.5) / 100
        pl *= 1 + rnd.gauss(0, 1.3) / 100
        cl *= 1 + rnd.gauss(0, 2) / 100
        gold.append([d, round(g, 2)])
        R.append([d, round(ry, 3)])
        TNX[d] = round(nom, 3)
        D.append([d, round(dxy, 3)])
        NQ.append([d, round(nq, 1)])
        VX.append([d, round(vix, 2)])
        SI[d], PL[d], CL[d] = si, pl, cl
    R = R[:-2]                                    # FRED متأخر جلستين
    weeks = [d for d in days if dt.date.fromisoformat(d).weekday() == 1]
    mm, nc, net, oi = [], [], 90000, 500000
    for d in weeks:
        dn, do = rnd.gauss(0, 12000), rnd.gauss(0, 15000)
        net += dn
        oi += do
        mm.append([d, int(200000 + net / 2), int(200000 - net / 2)])
        nc.append([d, 0, 0, 0, int(oi)])
    oi_daily = [[d, 500000 + i * 10] for i, d in enumerate(days[-10:])]
    months = sorted({d[:7] for d in days})
    gld, gldm, wgc, kg1, kg2 = [], [], [], 800000.0, 300000.0
    for m in months:
        f1, f2 = rnd.gauss(0, 8000), rnd.gauss(0, 3000)
        kg1 += f1
        kg2 += f2
        last_day = [d for d in days if d[:7] == m][-1]
        gld.append([last_day, round(kg1)])
        gldm.append([last_day, round(kg2)])
        usd = (f1 + f2) / 1000 * 2000 * F.OZ_PER_TONNE / 1e9
        wgc.append({"data_month": m, "global_flow_usd_bn": round(1.5 * usd + rnd.gauss(0, 0.5), 2),
                    "regions": {"north_america": {"flow_usd_bn": round(usd + rnd.gauss(0, 0.3), 2)}}})
    wgc = wgc[-26:-2]                            # WGC: سنتان، ومتأخر شهرين
    cb = [[f"{m}-01", 36000000 + i * 25000 + rnd.choice((0, 30000, -8000))] for i, m in enumerate(months[:-3])]
    d = {"macro": {"real10": R, "dxy": D, "nq": NQ, "vix": VX},
         "cot_disagg": {"mm": mm}, "noncomm": nc, "oi_daily": oi_daily,
         "wgc_etf": wgc, "etf": {"GLD": gld}, "etf2": {"GLDM": gldm},
         "central_banks": {"series": cb}}
    yahoo = {"%5ETNX": TNX, "SI=F": SI, "PL=F": PL, "CL=F": CL}
    return d, {"daily": gold}, yahoo


def install(prices, yahoo, offline=False):
    tmp = tempfile.mkdtemp(prefix="gold-est-")
    p = os.path.join(tmp, "prices.json")
    json.dump(prices, open(p, "w"))
    F.PRICES_OUT = p
    F.log = lambda *a: None

    def yd(sym, start=None):
        if offline:
            raise RuntimeError("offline")
        return dict(yahoo[sym])
    F.yahoo_daily = yd


def kinds_and_accuracy(ep):
    n = ep["nowcasts"]
    check(set(n) == {"real_yield", "cot_managed_money", "wgc_global_etf_flows", "central_banks"},
          f"pack: the four lagging reports are covered ({sorted(n)})")
    for k in ("real_yield", "cot_managed_money", "wgc_global_etf_flows"):
        e = n.get(k) or {}
        a = e.get("accuracy") or {}
        check(e.get("kind") == "estimate", f"{k}: labelled estimate")
        check(isinstance(a.get("n"), int) and a["n"] > 0 and a.get("direction_hit_rate") is not None
              and a.get("window") and isinstance(a.get("out_of_sample"), bool),
              f"{k}: accuracy with n, window and in/out of sample ({a})")
        check((e.get("official") or {}).get("as_of"), f"{k}: last official figure carries its date")
    check(n["real_yield"]["accuracy"]["out_of_sample"] and n["cot_managed_money"]["accuracy"]["out_of_sample"]
          and n["wgc_global_etf_flows"]["accuracy"]["out_of_sample"],
          "accuracy is out of sample for all three (WGC month by month since phase 1)")
    check(n["central_banks"]["kind"] == "base_rate", "central banks: labelled base rate, not estimate")
    c = ep.get("correlations") or {}
    check(c.get("kind") == "measurement" and c.get("thresholds") == {"r20": 0.44, "r60": 0.25, "r250": 0.12},
          f"correlations: measurement with significance thresholds 1.96/sqrt(n) ({c.get('thresholds')})")
    check(set(c.get("drivers") or {}) >= {"real_yield", "dollar", "nq", "vix", "silver", "platinum", "oil"},
          "correlations: every driver of the model pack")
    check(all(set(v) == {"r20", "r60", "r250", "as_of"} for v in c["drivers"].values()),
          "correlations: numbers and date only (no state_60d, no normal_sign)")
    x = ep.get("explained_20d") or {}
    check(x.get("kind") == "measurement" and x.get("regression_sessions") == 120 and "model_r2" in x,
          "explained share: measurement with r2 and its 120-session window, not called fair value")
    check((ep.get("metals_breadth") or {}).get("kind") == "measurement", "metals breadth: measurement")


def numbers_only(ep):
    keys = {k for k, _ in G.walk_keys(ep)}
    bad = keys & {"note", "reading", "how_to_fill", "method", "caveat", "state_60d", "normal_sign", *G.PRIVATE_PACK_NAMES}
    check(not bad, f"no model instruction or explanatory text in the published pack ({sorted(bad)})")


def official_replaces(d, prices, yahoo):
    # كل بيانات العائد الاسمي حتى آخر يوم رسمي فقط: لا تقدير، والرسمي يبقى
    last = d["macro"]["real10"][-1][0]
    y2 = {**yahoo, "%5ETNX": {k: v for k, v in yahoo["%5ETNX"].items() if k <= last}}
    install(prices, y2)
    ry = F.estimates_pack(d)["nowcasts"]["real_yield"]
    check(ry["estimate"] is None and ry["official"]["as_of"] == last,
          "official replaces the estimate: no newer nominal data → no real-yield estimate")
    install(prices, yahoo)
    ry = F.estimates_pack(d)["nowcasts"]["real_yield"]
    check(ry["estimate"] and ry["estimate"]["sessions_ahead"] == 2 and ry["estimate"]["as_of"] > last,
          "estimate covers only the sessions after the last official value (2)")
    w = F.estimates_pack(d)["nowcasts"]["wgc_global_etf_flows"]
    check(w["estimates"] and all(e["month"] > w["official"]["as_of"] for e in w["estimates"]),
          "WGC: estimates only for months after the last published one")


def gate(d, prices, yahoo):
    """بوابة الأهلية (المرحلة 0، 26 ديسمبر 2026): الحالات الثلاث، وأسباب الحجب، وعزل نموذج الحكم."""
    E, S = F.eligibility, F.estimate_score
    good, flat = [(10.0, 9.0), (-8.0, -7.0)] * 20, [(10.0, 0.1), (-8.0, -0.1)] * 20
    s = S(good)
    check(s["n"] == 40 and s["mae"] == 1.0 and s["mae_no_change"] == 9.0 and round(s["gain"], 3) == 0.889 and len(s["gain_halves"]) == 2,
          f"score: paired MAE against no change, whole sample and halves ({s})")
    check(E("x", s) == {"status": "display_only", "reason": None, "vs_no_change": s}, "gate: a clear win is shown, and stays away from the judge")
    check(E("x")["status"] == "research" and E("x", {})["reason"] == "small_sample", "gate: no measurement -> research (closed by default)")
    check(E("x", S(good[:24]))["reason"] == "small_sample", "gate: 24 readings are not enough")
    check(E("x", S(flat))["reason"] == "not_better", "gate: 1% better than no change is below the 5% threshold")
    check(E("x", S([(100.0, 4.96)] * 40))["reason"] == "not_better" and E("x", S([(100.0, 5.0)] * 40))["status"] == "display_only",
          "gate: 4.96% does not round up to 5%")
    check(E("x", S([(10.0, 9.9)] * 30 + [(10.0, -1.0)] * 30))["reason"] == "not_better", "gate: good on average but worse in the second half -> withheld")
    check(E("x", S([(0.0, 1.0)] * 40))["reason"] == "not_better", "gate: a reference with zero error grants no pass")
    check(E("x", s, "horizon")["status"] == "research", "gate: a record of another horizon does not carry over")
    allowed, F.JUDGE_ELIGIBLE = F.JUDGE_ELIGIBLE, ("x",)
    check(allowed == () and E("x", s)["status"] == "judge_eligible" and E("x", S(flat))["status"] == "research",
          "gate: the judge needs both the approved name and a pass; no name is approved today")
    F.JUDGE_ELIGIBLE = allowed

    n = F.estimates_pack(d)["nowcasts"]
    check(n["real_yield"]["status"] == "display_only" and n["real_yield"]["vs_no_change"]["n"] == 250,
          f"real yield: shown on its own record at the shown horizon ({n['real_yield'].get('vs_no_change')})")
    check(F.nowcast_real_yield(d)["track_record_250d"]["horizon_sessions"] == n["real_yield"]["estimate"]["sessions_ahead"] == 2,
          "real yield: accuracy is measured two sessions ahead, as shown, not one day scaled up")
    check(n["cot_managed_money"]["status"] == "research" and n["cot_managed_money"]["estimate"]["value"] is not None,
          f"COT: withheld ({n['cot_managed_money']['reason']}), and still computed and stored")
    w = n["wgc_global_etf_flows"]
    check(w["vs_no_change"]["n"] == 16 and w["accuracy"]["n"] == 16 and w["reason"] in (None, "not_better"),
          f"WGC: scored out of sample month by month against last month's flow, 16 of 24 months ({w['status']}, {w['vs_no_change']})")
    check([x["as_tested"] for x in w["estimates"]] == [True] + [False] * (len(w["estimates"]) - 1) and len(w["estimates"]) >= 2,
          f"WGC: only the complete month right after the last official one matches what was tested ({[x['month'] for x in w['estimates']]})")
    short = {**d, "wgc_etf": d["wgc_etf"][-14:]}
    ws = F.estimates_pack(short)["nowcasts"]["wgc_global_etf_flows"]
    check((ws["status"], ws["reason"], ws["vs_no_change"]["n"]) == ("research", "small_sample", 6),
          f"WGC: 14 months give 6 tested months, under the monthly minimum of 12 -> withheld ({ws['status']}, {ws['reason']})")
    check(F.eligibility("x", F.estimate_score([(10.0, 9.0), (-8.0, -7.0)] * 6), min_n=F.ELIG_MIN_N_MONTHLY)["status"] == "display_only"
          and F.eligibility("x", F.estimate_score([(10.0, 9.0), (-8.0, -7.0)] * 6))["reason"] == "small_sample",
          "gate: 12 readings are enough for a monthly estimate only")

    # لا تسرب من المستقبل: تغيير الأرقام الرسمية التي لم تكن معروفة عند التقدير لا يغيّر التقدير نفسه (وهو يغيّر الفعلي)
    def last_pair(fn, dd):
        got, orig = [], F.estimate_score
        F.estimate_score = lambda pairs: (got.append(pairs[-1]), orig(pairs))[1]
        try:
            fn(dd)
        finally:
            F.estimate_score = orig
        return got[0]
    cp = json.loads(json.dumps(d))
    for r in cp["macro"]["real10"][-2:]:
        r[1] += 5.0
    a, b = last_pair(F.nowcast_real_yield, d), last_pair(F.nowcast_real_yield, cp)
    check(a[1] == b[1] and a[0] != b[0], f"no look-ahead: the last real-yield forecast ignores the 2 unknown official values ({a} -> {b})")
    cp = json.loads(json.dumps(d))
    cp["cot_disagg"]["mm"][-1][1] += 90000
    a, b = last_pair(F.nowcast_cot, d), last_pair(F.nowcast_cot, cp)
    check(a[1] == b[1] and a[0] != b[0], "no look-ahead: the last COT forecast ignores the report it forecasts")

    # جلسة جارية: ^TNX لليوم سعر لا إغلاق
    today = dt.datetime.now(dt.timezone.utc).astimezone(F.NEW_YORK).date() + dt.timedelta(days=1)
    install(prices, {**yahoo, "%5ETNX": {**yahoo["%5ETNX"], today.isoformat(): 99.0}})
    check(F.estimates_pack(d)["nowcasts"]["real_yield"]["estimate"]["as_of"] < today.isoformat(), "real yield: an unfinished session is not used")
    install(prices, yahoo)

    # قيمة مميزة في كل تقدير: لا تصل إلى حزمة الحكم بأي حالة عرض، وتصل فقط بالاسم المعتمد والاجتياز معًا
    fns = ("nowcast_real_yield", "nowcast_cot", "nowcast_wgc_etf")
    saved = {f: getattr(F, f) for f in fns}
    for status in ("research", "display_only", None):
        for f in fns:
            setattr(F, f, lambda dd, st=status: {"mark": 987654321, **({"eligibility": {"status": st}} if st else {})})
        pack = F.nowcast_pack(d)
        check("987654321" not in json.dumps(pack) and "central_banks" in pack and "cpi" in pack, f"judge pack: status {status} never reaches it")
    F.JUDGE_ELIGIBLE = ("cot_managed_money",)
    held = json.dumps(F.nowcast_pack(d))
    F.nowcast_cot = lambda dd: {"mark": 987654321, "eligibility": {"status": "judge_eligible"}}
    check("987654321" not in held and json.dumps(F.nowcast_pack(d)).count("987654321") == 1, "judge pack: an approved estimate enters only while it passes")
    F.JUDGE_ELIGIBLE = allowed
    for f, v in saved.items():
        setattr(F, f, v)


def isolation(d, prices, yahoo):
    prev = {"estimates": {"asof": "2026-12-01T00:00:00+00:00", "nowcasts": {"x": 1}}, "macro": d["macro"]}
    data = {**prev, "other": {"keep": True}}
    before = json.dumps({k: v for k, v in data.items() if k != "estimates"}, sort_keys=True)
    orig = F.estimates_pack
    F.estimates_pack = lambda dd: (_ for _ in ()).throw(RuntimeError("Yahoo down"))
    state = {}
    st = F.update_estimates(data, prev, state, "2026-12-05T10:00:00+00:00")
    F.estimates_pack = orig
    check(st["ok"] is False and "Yahoo down" in st["error"], "isolation: failure is reported as a source in status")
    check(data["estimates"] == prev["estimates"], "isolation: the previous pack stays when the computation fails")
    check(json.dumps({k: v for k, v in data.items() if k != "estimates"}, sort_keys=True) == before,
          "isolation: the rest of data.json is untouched")
    install(prices, yahoo)
    data = {**prev}
    st = F.update_estimates(data, prev, state, "2026-12-05T10:30:00+00:00")
    check(data["estimates"] == prev["estimates"] and st["checked"] == "2026-12-05T10:00:00+00:00",
          "schedule: not recomputed within 3 hours, previous pack kept")
    st = F.update_estimates(data, prev, state, "2026-12-05T13:00:00+00:00")
    check(st["ok"] and data["estimates"]["asof"] == "2026-12-05T13:00:00+00:00" and "nowcasts" in data["estimates"],
          "schedule: recomputed after 3 hours")
    st["checked"] = "2026-12-05T13:00:00+00:00"
    data = {**d, **prev}
    F.update_estimates(data, prev, {"estimates": dict(st)}, "2026-12-05T13:30:00+00:00", new_report=True)
    check(data["estimates"]["asof"] == "2026-12-05T13:30:00+00:00", "schedule: recomputed at once when an official report lands")
    install(prices, yahoo, offline=True)
    data = {**d, **prev}
    st = F.update_estimates(data, prev, {}, "2026-12-05T13:00:00+00:00")
    check(st["ok"] and "real_yield" not in data["estimates"]["nowcasts"] and "cot_managed_money" in data["estimates"]["nowcasts"],
          "isolation: Yahoo offline drops only the parts that need it")
    install(prices, yahoo)


def guard_mutations(ep):
    good = {"estimates": {"asof": "x", **ep}}
    def viol(data):
        orig = G.rj
        G.rj = lambda f, default=None: data if f == "data.json" else orig(f, default)
        G.tracked = lambda: ["data.json"]
        try:
            V, _ = G.check({}, {}) if G.check.__code__.co_argcount >= 2 else G.check({})
        except Exception as e:     # noqa: BLE001
            return [("error", "", repr(e))]
        finally:
            G.rj = orig
        return [v for v in V if v[1] in ("11", "26")]
    check(not viol(good), f"guard: the real pack passes article 11 ({viol(good)[:2]})")
    m = json.loads(json.dumps(good))
    m["estimates"]["nowcasts"]["cot_managed_money"].pop("kind")
    check(any("وسم" in v[2] for v in viol(m)), "guard mutation: a dropped label is caught")
    m = json.loads(json.dumps(good))
    m["estimates"]["nowcasts"]["real_yield"]["accuracy"].pop("n")
    check(any("دقة" in v[2] for v in viol(m)), "guard mutation: an estimate without n is caught")
    m = json.loads(json.dumps(good))
    m["estimates"]["explained_20d"]["reading"] = "x"
    check(any("موجّه للنموذج" in v[2] for v in viol(m)), "guard mutation: an explanatory reading field is caught")
    m = json.loads(json.dumps(good))
    m["estimates"]["nowcasts"]["real_yield"].update(estimate=None, accuracy={})
    check(not viol(m), "guard: official only (estimate replaced, no accuracy) is not a violation")
    m["estimates"]["nowcasts"]["real_yield"]["estimate"] = {"value": 1.9}
    check(any("دقة" in v[2] for v in viol(m)), "guard mutation: an estimate present without accuracy is caught")
    m = json.loads(json.dumps(good))
    m["hidden_nowcasts"] = {"note": "PRIVATE"}
    check(any(v[0] == "hidden" for v in viol(m)), "guard mutation: the model pack name in data.json is caught")


def digest_unchanged(d):
    src = open(os.path.join(ROOT, "fetch_gold.py"), encoding="utf-8").read()
    check('g["hidden_correlations"] = cp' in src and 'g["hidden_nowcasts"] = nowcast_pack(d)' in src,
          "AI digest still sends both packs under their old names (fable.md rule 9 unchanged)")
    check("PRIVATE context for your reasoning only" in src and "PRIVATE estimates of reports that are not out yet" in src,
          "AI digest still carries the model instructions of both packs")
    fable = open(os.path.join(ROOT, "prompts", "fable.md"), encoding="utf-8").read()
    check("الأقسام المخفية (hidden_correlations وhidden_nowcasts) سرّية" in fable, "fable.md rule 9 untouched")


def main():
    d, prices, yahoo = synth()
    install(prices, yahoo)
    ep = F.estimates_pack(d)
    kinds_and_accuracy(ep)
    numbers_only(ep)
    official_replaces(d, prices, yahoo)
    gate(d, prices, yahoo)
    isolation(d, prices, yahoo)
    guard_mutations(ep)
    digest_unchanged(d)
    if "--fixtures" in sys.argv:
        out = sys.argv[sys.argv.index("--fixtures") + 1]
        os.makedirs(out, exist_ok=True)
        base = json.load(open(os.path.join(ROOT, "data.json"), encoding="utf-8"))
        base["estimates"] = {"asof": "2026-12-05T10:00:00+00:00", **ep}
        json.dump(base, open(os.path.join(out, "data_est.json"), "w", encoding="utf-8"), ensure_ascii=False)
        none = {k: v for k, v in base.items() if k != "estimates"}
        json.dump(none, open(os.path.join(out, "data_noest.json"), "w", encoding="utf-8"), ensure_ascii=False)
        json.dump(ep, open(os.path.join(out, "est.json"), "w", encoding="utf-8"), ensure_ascii=False)
        print("fixtures written to", out)
    print(f"\n{len(FAILS)} failure(s)")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
