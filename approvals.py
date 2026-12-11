"""قرارات الصيدلي البشرية. هذه الدوال لا تُعطى للوكيل أبداً؛ تُستدعى فقط من شاشة الموافقة."""
import json
from datetime import date, datetime

import config
import db
import messaging


def pending():
    with db.conn() as c:
        rows = c.execute("SELECT * FROM approvals WHERE status='pending' ORDER BY id").fetchall()
    return [{**dict(r), "evidence": json.loads(r["evidence"])} for r in rows]


def _order_lines(a, decided_by: str) -> list:
    ev = json.loads(a["evidence"])
    row = next((r for r in ev["comparison"]["ranking"] if r["supplier_id"] == a["supplier_id"]), {})
    lines = ["طلبية معتمدة - RefillGuard", f"رقم الموافقة: {a['id']}", f"الصنف: {a['item']}",
             f"الكمية: {a['qty']} عبوة", f"المورد: {a['supplier_id']}",
             f"سعر الوحدة الصافي: {row.get('unit_net', '-')}", f"الإجمالي التقديري: {row.get('total', '-')}",
             f"التوصيل (أيام): {row.get('delivery_days', '-')}", f"سبب الوكيل: {a['rationale']}",
             f"وافق عليها: {decided_by}", f"تاريخ الطلبية: {date.today().isoformat()}"]
    return lines


def _write_order_file(a, decided_by: str) -> str:
    """ملف طلبية جاهز للاستخدام يُنشأ عند الموافقة فقط (إجراء حقيقي خارج الواجهة)."""
    config.OUTBOX.mkdir(parents=True, exist_ok=True)
    path = config.OUTBOX / f"order_{a['id']}.txt"
    path.write_text("\n".join(_order_lines(a, decided_by)), encoding="utf-8")
    return str(path)


def approve(approval_id: int, decided_by: str, notify_email: str = None):
    with db.conn() as c:
        a = c.execute("SELECT * FROM approvals WHERE id=? AND status='pending'", (approval_id,)).fetchone()
        if not a:
            return {"error": "الطلب غير موجود أو تم البت فيه"}
        c.execute("UPDATE approvals SET status='approved', decided_at=?, decided_by=? WHERE id=?",
                  (datetime.now().isoformat(timespec="seconds"), decided_by, approval_id))
        c.execute("INSERT INTO orders(approval_id,item,qty,supplier_id,created_at) VALUES(?,?,?,?,?)",
                  (approval_id, a["item"], a["qty"], a["supplier_id"], date.today().isoformat()))
        c.execute("UPDATE items SET incoming_qty = incoming_qty + ? WHERE name=?", (a["qty"], a["item"]))
    msg = messaging.send("order", "supplier_sim", a["supplier_id"],
                         f"طلبية مؤكدة: {a['item']} × {a['qty']} عبوة. وافق عليها: {decided_by}.")
    out = {"status": "approved", "order_message": msg, "order_file": _write_order_file(dict(a), decided_by)}
    if notify_email:
        lines = _order_lines(dict(a), decided_by)
        out["email"] = {"to": notify_email, **messaging.send_to(notify_email, f"طلبية معتمدة: {a['item']}", "\n".join(lines))}
    return out


def reject(approval_id: int, decided_by: str, note: str = ""):
    with db.conn() as c:
        n = c.execute("UPDATE approvals SET status='rejected', decided_at=?, decided_by=?, note=? "
                      "WHERE id=? AND status='pending'",
                      (datetime.now().isoformat(timespec="seconds"), decided_by, note, approval_id)).rowcount
    return {"status": "rejected"} if n else {"error": "الطلب غير موجود أو تم البت فيه"}
