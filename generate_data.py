"""يولّد بيانات اصطناعية بالكامل (لا يوجد أي مريض حقيقي).
الاستخدام:  python generate_data.py A     أو     python generate_data.py B
"""
import json
import math
import random
import re
import sys
from datetime import timedelta

import pandas as pd

import config
import db

ITEMS = [  # (الاسم، الشكل، حجم الرف المستهدف)
    "Amlodipine 5mg tab", "Metformin 850mg tab", "Atorvastatin 20mg tab", "Bisoprolol 5mg tab",
    "Levothyroxine 50mcg tab", "Furosemide 40mg tab", "Enalapril 10mg tab", "Losartan 50mg tab",
    "Glimepiride 2mg tab", "Aspirin 100mg tab", "Lansoprazole 30mg cap", "Salbutamol 100mcg inhaler",
]
SHELF_TARGET = 5
N_PATIENTS = 30

# السيناريو يحدد حالة الرف والمخزن لكل صنف: ok / shelf_low / store_low / out
SCENARIOS = {
    "A": {2: "shelf_low", 5: "shelf_low", 1: "store_low", 7: "store_low"},
    "B": {0: "store_low", 1: "store_low", 3: "store_low", 4: "store_low", 6: "store_low",
          8: "store_low", 2: "out", 5: "shelf_low"},
}


def key_of(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def generate(scenario: str = "A", seed: int = 42):
    rnd = random.Random(seed)
    config.DATA.mkdir(exist_ok=True)
    db.reset()
    today = config.SIM_TODAY

    # --- المرضى الوهميون وسجل الصرف (3 أشهر) ---
    chronic_counts = {n: 0 for n in ITEMS}
    with db.conn() as c:
        for i, name in enumerate(ITEMS, 1):
            c.execute("INSERT INTO items(id,name,key,shelf_qty,store_qty,shelf_target) VALUES(?,?,?,?,?,?)",
                      (i, name, key_of(name), 0, 0, SHELF_TARGET))
        for p in range(1, N_PATIENTS + 1):
            c.execute("INSERT INTO patients(id,code,phone) VALUES(?,?,?)",
                      (p, f"P{p:03d}", f"FAKE-{p:04d}"))
            for item_id in rnd.sample(range(1, len(ITEMS) + 1), rnd.randint(1, 3)):
                last = today - timedelta(days=rnd.randint(5, 33))
                for k in range(4):  # آخر 4 مرات صرف
                    d = last - timedelta(days=30 * k)
                    c.execute("INSERT INTO dispensing VALUES(?,?,?,?)", (p, item_id, d.isoformat(), 1))
                chronic_counts[ITEMS[item_id - 1]] += 1

        # --- المخزون حسب السيناريو ---
        for i, name in enumerate(ITEMS):
            monthly = max(6, chronic_counts[name] + 6)
            state = SCENARIOS[scenario].get(i, "ok")
            shelf = {"ok": SHELF_TARGET, "shelf_low": 1, "store_low": 3, "out": 0}[state]
            store = {"ok": math.ceil(monthly * 1.4), "shelf_low": math.ceil(monthly * 1.2),
                     "store_low": 2, "out": 0}[state]
            c.execute("UPDATE items SET shelf_qty=?, store_qty=? WHERE name=?", (shelf, store, name))

    # --- ملفا مبيعات بصيغتين مختلفتين (فوضى مقصودة) ---
    rows = []
    for name in ITEMS:
        monthly = max(6, chronic_counts[name] + 6)
        for d in range(90, 0, -1):
            qty = 1 if rnd.random() < monthly / 30 else 0
            if rnd.random() < monthly / 60:
                qty += 1
            if qty:
                rows.append((today - timedelta(days=d), name, qty))
    rows.sort()
    half = len(rows) // 2
    a, b = rows[:half], rows[half:]
    pd.DataFrame(a, columns=["date", "item", "qty"]).to_csv(config.DATA / "sales_branch_A.csv", index=False)
    dfb = pd.DataFrame(b, columns=["التاريخ", "الصنف", "الكمية"])
    dfb["التاريخ"] = pd.to_datetime(dfb["التاريخ"]).dt.strftime("%d/%m/%Y")
    dfb["الصنف"] = dfb["الصنف"].map(lambda s: rnd.choice([s.upper() + ".", s.replace("mg", " mg"), s]))
    for idx in rnd.sample(range(len(dfb)), 8):          # صفوف ناقصة مقصودة
        dfb.loc[idx, rnd.choice(["التاريخ", "الكمية"])] = None
    dfb.to_excel(config.DATA / "sales_export_B.xlsx", index=False)

    # --- الموردون وعروضهم (ملفان بصيغتين مختلفتين) ---
    (config.DATA / "suppliers.json").write_text(json.dumps(
        [{"id": "big", "name": "المورد الكبير"}, {"id": "small", "name": "المورد الصغير"}],
        ensure_ascii=False, indent=1), encoding="utf-8")
    big, small = [], []
    for i, name in enumerate(ITEMS):
        base = round(rnd.uniform(0.9, 6.0), 2)
        big.append({"item": name, "unit_price": base, "min_qty_for_discount": 20,
                    "discount_pct": 8, "delivery_days": 2, "shelf_life_months": 24 if i != 4 else 5})
        small.append({"product": name.upper(), "price": round(base * rnd.uniform(0.93, 1.1), 2),
                      "days": 1, "bulk": {"qty": 30, "pct": 12}, "expiry_months": 18})
    small.append({"product": "AMLODIPINE 10MG TAB", "price": 0.5, "days": 1,
                  "bulk": {"qty": 10, "pct": 5}, "expiry_months": 18})   # منتج مختلف: يجب ألا يُنصح به
    pd.DataFrame(big).to_csv(config.DATA / "offers_big.csv", index=False)
    (config.DATA / "offers_small.json").write_text(json.dumps(small, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"scenario": scenario, "items": len(ITEMS), "patients": N_PATIENTS, "sales_rows": len(rows)}


if __name__ == "__main__":
    print(generate(sys.argv[1] if len(sys.argv) > 1 else "A"))
