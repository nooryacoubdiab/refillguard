"""محاكاة أثر الوكيل على بيانات اصطناعية: مقارنة سياسة طلب ثابتة بسياسة الوكيل لمدة 60 يوماً.
هذه نتائج محاكاة وليست نتائج ميدانية، وتعتمد على الافتراضات المكتوبة أدناه.
الاستخدام:  python simulate_impact.py [عدد_التكرارات]
"""
import math
import sys

import numpy as np

import config
import db
import generate_data
import tools

DAYS, LEAD = 60, 2
# افتراضات سياسة "الأسلوب الحالي" (كما وصفته الصيدلية: طلب بحسب الاستهلاك وزيارات المندوبين، بلا توقع آلي):
MANUAL_REVIEW_EVERY, MANUAL_MIN, MANUAL_ORDER = 7, 5, 20


def setup(scenario):
    generate_data.generate(scenario)
    sales, _ = tools.load_sales()
    since = sales.date.max() - np.timedelta64(90, "D")
    out = []
    for it in tools.list_items()["items"]:
        key = generate_data.key_of(it["name"])
        rate = float(sales[(sales.key == key) & (sales.date >= since)].qty.sum()) / 90
        f = tools.forecast_demand(it["name"])["forecast_30d"]
        out.append({"rate": rate, "stock": it["shelf"] + it["store"], "forecast": f, "rp": math.ceil(f * 0.5)})
    return out


def simulate(policy, item, rng):
    on_hand, pipe, unmet, orders, inv = item["stock"], [], 0, 0, 0
    for day in range(DAYS):
        on_hand += sum(q for d, q in pipe if d == day)
        pipe = [(d, q) for d, q in pipe if d > day]
        demand = int(rng.poisson(item["rate"]))
        served = min(on_hand, demand)
        unmet += demand - served
        on_hand -= served
        incoming = sum(q for _, q in pipe)
        if policy == "manual":
            if day % MANUAL_REVIEW_EVERY == 0 and on_hand + incoming < MANUAL_MIN:
                pipe.append((day + LEAD, MANUAL_ORDER)); orders += 1
        else:  # الوكيل: مراجعة يومية وكمية محسوبة من التوقع
            if on_hand + incoming <= item["rp"]:
                pipe.append((day + LEAD, max(1, item["forecast"] - on_hand - incoming))); orders += 1
        inv += on_hand
    return unmet, orders, inv / DAYS


def run(scenario, runs=300):
    items = setup(scenario)
    res = {}
    for policy in ("manual", "agent"):
        tot = []
        for seed in range(runs):
            rng = np.random.default_rng(seed)
            r = [simulate(policy, it, rng) for it in items]
            tot.append((sum(x[0] for x in r), sum(x[1] for x in r), sum(x[2] for x in r)))
        a = np.array(tot).mean(axis=0)
        res[policy] = {"unmet_units": round(float(a[0]), 1), "orders": round(float(a[1]), 1), "avg_stock_packs": round(float(a[2]), 1)}
    return res


if __name__ == "__main__":
    runs = int(sys.argv[1]) if len(sys.argv) > 1 else 300
    for sc in ("A", "B"):
        r = run(sc, runs)
        print(f"\nالسيناريو {sc} (متوسط {runs} تشغيلاً عشوائياً، {DAYS} يوماً، 12 صنفاً)")
        print(f"{'':10}{'عبوات غير ملبّاة':>18}{'عدد الطلبيات':>16}{'متوسط المخزون':>16}")
        for pol, name in (("manual", "ثابتة"), ("agent", "الوكيل")):
            x = r[pol]
            print(f"{name:10}{x['unmet_units']:>18}{x['orders']:>16}{x['avg_stock_packs']:>16}")
    generate_data.generate("A")
