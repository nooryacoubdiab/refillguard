"""أدوات الوكيل. كل أداة دالة عادية تُرجع قاموساً. الوكيل (النموذج اللغوي) يختار أي أداة يستدعي ومتى."""
import json
import math
from datetime import date, timedelta

import pandas as pd

import config
import db
import messaging
from generate_data import key_of


class ToolError(Exception):
    pass


# ---------- قراءة الملفات الفوضوية ----------
COLS = {"date": {"date", "التاريخ", "تاريخ"}, "item": {"item", "الصنف", "اسم الصنف", "product"},
        "qty": {"qty", "الكمية", "quantity"}}


def load_sales():
    frames, rows_in = [], 0
    for f in sorted(config.DATA.glob("sales_*")):
        df = pd.read_excel(f) if f.suffix in (".xlsx", ".xls") else pd.read_csv(f)
        ren = {c: std for c in df.columns for std, syn in COLS.items() if str(c).strip().lower() in syn}
        df = df.rename(columns=ren)
        if not {"date", "item", "qty"} <= set(df.columns):
            continue
        rows_in += len(df)
        s = df["date"].astype(str)
        d = pd.to_datetime(s, format="ISO8601", errors="coerce").fillna(
            pd.to_datetime(s, format="%d/%m/%Y", errors="coerce"))
        out = pd.DataFrame({"date": d, "key": df["item"].map(key_of),
                            "qty": pd.to_numeric(df["qty"], errors="coerce")})
        frames.append(out.dropna().query("qty > 0"))
    allf = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["date", "key", "qty"])
    return allf, {"rows_in": rows_in, "rows_used": len(allf), "rows_dropped": rows_in - len(allf)}


def _item(name):
    with db.conn() as c:
        r = c.execute("SELECT * FROM items WHERE name=? OR key=?", (name, key_of(name))).fetchone()
    if not r:
        raise ToolError(f"صنف غير معروف: {name}")
    return dict(r)


def _due(days):
    """المرضى المستحقون للتجديد خلال days يوماً (من سجل الصرف) -> {item_name: [patient_codes]}"""
    limit = (config.SIM_TODAY + timedelta(days=days)).isoformat()
    q = """SELECT i.name, p.code FROM (SELECT patient_id, item_id, MAX(date) d FROM dispensing
           GROUP BY patient_id, item_id) l JOIN items i ON i.id=l.item_id JOIN patients p ON p.id=l.patient_id"""
    out = {}
    with db.conn() as c:
        for r in c.execute(q):
            last = pd.Timestamp(c.execute("SELECT MAX(date) FROM dispensing d JOIN patients p ON p.id=d.patient_id "
                                          "JOIN items i ON i.id=d.item_id WHERE p.code=? AND i.name=?",
                                          (r["code"], r["name"])).fetchone()[0]).date()
            if (last + timedelta(days=config.SUPPLY_DAYS)).isoformat() <= limit:
                out.setdefault(r["name"], []).append(r["code"])
    return out


def _demand(item):
    sales, rep = load_sales()
    since = pd.Timestamp(config.SIM_TODAY) - pd.Timedelta(days=90)
    s = sales[(sales.key == item["key"]) & (sales.date >= since)]
    baseline = float(s.qty.sum()) / 90 * config.HORIZON_DAYS
    due = len(_due(config.HORIZON_DAYS).get(item["name"], []))
    forecast = math.ceil(max(baseline, due) * config.SAFETY)
    return {"baseline_30d": round(baseline, 1), "chronic_due_30d": due, "forecast_30d": forecast,
            "method": "forecast = max(متوسط المبيعات الفعلي لـ90 يوماً، عدد المرضى المزمنين المستحقين) × 1.2 هامش أمان",
            "data_quality": rep}


# ---------- الأدوات ----------
def list_items():
    with db.conn() as c:
        return {"items": [dict(r) for r in c.execute("SELECT name, shelf_qty AS shelf, store_qty AS store FROM items")]}


def get_due_refills(days: int = 7):
    d = _due(days)
    return {"days": days, "due_per_item": {k: len(v) for k, v in d.items()},
            "patients_due": len({p for v in d.values() for p in v})}


def forecast_demand(item: str):
    it = _item(item)
    return {"item": it["name"], **_demand(it)}


def check_stock(item: str):
    it = _item(item)
    f = _demand(it)["forecast_30d"]
    shelf, store, inc = it["shelf_qty"], it["store_qty"], it["incoming_qty"]
    on_hand = shelf + store
    rp = math.ceil(f * 0.5)
    needs_transfer = shelf < config.SHELF_MIN and store > 0
    transfer = min(store, it["shelf_target"] - shelf) if needs_transfer else 0
    needs_order = on_hand + inc <= rp
    return {"item": it["name"], "shelf": shelf, "store": store, "incoming": inc, "on_hand": on_hand,
            "forecast_30d": f, "reorder_point": rp, "needs_transfer": needs_transfer, "transfer_qty": transfer,
            "needs_order": needs_order,
            "suggested_order_qty": max(0, f - on_hand - inc) if needs_order else 0,
            "status": "out_of_stock" if on_hand == 0 else "ok"}


def check_all_stock():
    """حالة كل الأصناف دفعة واحدة (يوفّر عشرات الاستدعاءات). due_7d = مرضى مستحقون خلال 7 أيام."""
    due = _due(7)
    out = []
    for r in list_items()["items"]:
        c = check_stock(r["name"])
        out.append({"item": c["item"], "shelf": c["shelf"], "store": c["store"], "incoming": c["incoming"],
                    "forecast_30d": c["forecast_30d"], "needs_transfer": c["needs_transfer"],
                    "transfer_qty": c["transfer_qty"], "needs_order": c["needs_order"],
                    "suggested_order_qty": c["suggested_order_qty"], "due_7d": len(due.get(r["name"], []))})
    return {"items": out}


def send_transfer_alert(item: str, qty: int):
    it = _item(item)
    if qty <= 0 or qty > it["store_qty"]:
        raise ToolError("كمية النقل غير صالحة (أكبر من المخزن أو صفر)")
    text = f"تنبيه: انقل {qty} عبوة من ({it['name']}) من المخزن الداخلي إلى الرف."
    return {"alert": messaging.send("transfer_alert", "staff", "pharmacy_staff", text), "qty": qty}


def _suppliers():
    return json.loads((config.DATA / "suppliers.json").read_text(encoding="utf-8"))


def request_quotes(item: str, qty: int):
    it = _item(item)
    if qty <= 0:
        raise ToolError("الكمية يجب أن تكون أكبر من صفر")
    sent = []
    for s in _suppliers():
        text = (f"السلام عليكم، نرجو عرض سعركم للمنتج: {it['name']}، الكمية: {qty} عبوة، "
                f"مع الخصم على الكمية ومدة التوصيل وتاريخ الصلاحية. شكراً.")
        sent.append({"supplier": s["id"], **messaging.send("rfq", "supplier_sim", s["id"], text)})
    return {"item": it["name"], "qty": qty, "rfq_sent": sent}


def read_offers(item: str):
    it = _item(item)
    offers = []
    big = pd.read_csv(config.DATA / "offers_big.csv")
    for r in big.to_dict("records"):
        offers.append({"supplier_id": "big", "product": r["item"], "unit_price": float(r["unit_price"]),
                       "bulk_qty": int(r["min_qty_for_discount"]), "bulk_pct": float(r["discount_pct"]),
                       "delivery_days": int(r["delivery_days"]), "shelf_life_months": int(r["shelf_life_months"])})
    for r in json.loads((config.DATA / "offers_small.json").read_text(encoding="utf-8")):
        offers.append({"supplier_id": "small", "product": r["product"], "unit_price": float(r["price"]),
                       "bulk_qty": int(r["bulk"]["qty"]), "bulk_pct": float(r["bulk"]["pct"]),
                       "delivery_days": int(r["days"]), "shelf_life_months": int(r["expiry_months"])})
    same = [o for o in offers if key_of(o["product"]) == it["key"]]
    other = [o for o in offers if key_of(o["product"]) != it["key"] and
             key_of(o["product"]).split("mg")[0][:6] == it["key"].split("mg")[0][:6]]
    return {"item": it["name"], "offers_same_product": same, "offers_other_products": other}


def compare_offers(item: str, qty: int):
    it = _item(item)
    if qty <= 0:
        raise ToolError("الكمية يجب أن تكون أكبر من صفر")
    monthly = max(1, _demand(it)["forecast_30d"])
    o = read_offers(item)
    ranking = []
    for x in o["offers_same_product"]:
        net = x["unit_price"] * (1 - x["bulk_pct"] / 100) if qty >= x["bulk_qty"] else x["unit_price"]
        safe_qty = int(monthly * x["shelf_life_months"] * 0.8)
        ranking.append({**x, "unit_net": round(net, 3), "total": round(net * qty, 2),
                        "bulk_discount_applied": qty >= x["bulk_qty"],
                        "expiry_risk": qty > safe_qty, "max_qty_before_expiry": safe_qty})
    ranking.sort(key=lambda r: (r["expiry_risk"], r["total"]))
    return {"item": it["name"], "qty": qty, "ranking": ranking, "best": ranking[0] if ranking else None,
            "flagged_other_products": o["offers_other_products"],
            "note": "المقارنة للمنتج نفسه فقط. العروض لمنتجات مختلفة تُعرض للصيدلي للعلم دون توصية."}


def propose_order(item: str, qty: int, supplier_id: str, rationale: str):
    it = _item(item)
    cmp = compare_offers(it["name"], qty)
    if supplier_id not in {r["supplier_id"] for r in cmp["ranking"]}:
        raise ToolError("المورد المختار ليس لديه عرض للمنتج نفسه")
    with db.conn() as c:
        ex = c.execute("SELECT id FROM approvals WHERE item=? AND status='pending'", (it["name"],)).fetchone()
        if ex:
            return {"approval_id": ex["id"], "status": "pending", "note": "يوجد طلب موافقة معلّق لهذا الصنف"}
        ev = {"stock": check_stock(it["name"]), "forecast": _demand(it), "comparison": cmp}
        cur = c.execute("INSERT INTO approvals(item,qty,supplier_id,rationale,evidence,created_at) VALUES(?,?,?,?,?,?)",
                        (it["name"], qty, supplier_id, rationale, json.dumps(ev, ensure_ascii=False),
                         date.today().isoformat()))
        aid = cur.lastrowid
    messaging.send("approval_needed", "staff", "pharmacist",
                   f"طلبية بانتظار موافقتك: {it['name']} × {qty} من {supplier_id}. السبب: {rationale}")
    return {"approval_id": aid, "status": "pending", "message": "بانتظار موافقة الصيدلي. لم يُرسل أي شيء بعد."}


def notify_ready_patients(item: str):
    it = _item(item)
    due = _due(7).get(it["name"], [])
    on_hand = it["shelf_qty"] + it["store_qty"]
    if not due or on_hand < len(due):
        return {"item": it["name"], "sent": 0, "reason": "لا مستحقين أو المخزون لا يغطيهم"}
    for p in due:
        messaging.send_patient_ready(p)
    return {"item": it["name"], "sent": len(due), "note": "رسالة عامة بلا اسم دواء (محاكاة)"}


def _obj(props, req):
    return {"type": "object", "properties": props, "required": req}


S, I = {"type": "string"}, {"type": "integer"}
REGISTRY = {
    "list_items": (list_items, "قائمة الأصناف وكمية الرف والمخزن", _obj({}, [])),
    "get_due_refills": (get_due_refills, "عدد المرضى المستحقين للتجديد لكل صنف خلال عدد أيام", _obj({"days": I}, [])),
    "forecast_demand": (forecast_demand, "توقع الطلب لـ30 يوماً لصنف مع الأساس الحسابي", _obj({"item": S}, ["item"])),
    "check_all_stock": (check_all_stock, "حالة كل الأصناف دفعة واحدة: الرف والمخزن والتوقع وهل يحتاج نقلاً أو طلباً وعدد المرضى المستحقين", _obj({}, [])),
    "check_stock": (check_stock, "حالة الرف والمخزن لصنف وهل يحتاج نقلاً أو طلباً وكم الكمية المقترحة", _obj({"item": S}, ["item"])),
    "send_transfer_alert": (send_transfer_alert, "تنبيه الموظف لنقل كمية من المخزن إلى الرف", _obj({"item": S, "qty": I}, ["item", "qty"])),
    "request_quotes": (request_quotes, "إرسال طلب عرض سعر بالعربية لكل الموردين", _obj({"item": S, "qty": I}, ["item", "qty"])),
    "read_offers": (read_offers, "قراءة عروض الموردين (ملفات بصيغ مختلفة)", _obj({"item": S}, ["item"])),
    "compare_offers": (compare_offers, "مقارنة العروض للمنتج نفسه بحسب الكمية مع خطر انتهاء الصلاحية", _obj({"item": S, "qty": I}, ["item", "qty"])),
    "propose_order": (propose_order, "تجهيز طلبية مقترحة وإرسالها لموافقة الصيدلي (لا ترسل شيئاً)", _obj({"item": S, "qty": I, "supplier_id": S, "rationale": S}, ["item", "qty", "supplier_id", "rationale"])),
    "notify_ready_patients": (notify_ready_patients, "رسالة عامة للمرضى المستحقين إذا كان الدواء متوفراً", _obj({"item": S}, ["item"])),
}
SCHEMAS = [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
           for n, (_, d, p) in REGISTRY.items()]


def call(name, args):
    if name not in REGISTRY:
        return {"error": f"أداة غير موجودة: {name}"}
    try:
        return REGISTRY[name][0](**(args or {}))
    except (ToolError, TypeError, KeyError) as e:
        return {"error": str(e)}
