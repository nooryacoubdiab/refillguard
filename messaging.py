"""إرسال الرسائل. كل رسالة تُسجَّل في قاعدة البيانات. تنبيهات الفريق تُرسل عبر تيليجرام إن كان مُعدّاً (اختياري).
رسائل المرضى والموردين محاكاة فقط (لا تُرسل خارج النظام) حتى لا تكون هناك كلفة أو بيانات حقيقية."""
from datetime import datetime

import requests

import config
import db

TELEGRAM_KINDS = {"transfer_alert", "rfq", "order", "approval_needed"}
PATIENT_TEMPLATE = "طلبك جاهز للاستلام من الصيدلية."   # لا يحتوي اسم الدواء عمداً


def telegram_ready() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def send(kind: str, channel: str, recipient: str, text: str) -> dict:
    status = "logged"
    if kind in TELEGRAM_KINDS and telegram_ready():
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                json={"chat_id": config.TELEGRAM_CHAT_ID, "text": text}, timeout=10)
            status = "sent_telegram" if r.ok else f"telegram_failed_{r.status_code}"
        except Exception as e:  # الشبكة قد تفشل أثناء العرض؛ لا نوقف النظام
            status = f"telegram_error_{type(e).__name__}"
    with db.conn() as c:
        cur = c.execute(
            "INSERT INTO messages(kind,channel,recipient,text,status,created_at) VALUES(?,?,?,?,?,?)",
            (kind, channel, recipient, text, status, datetime.now().isoformat(timespec="seconds")))
        return {"message_id": cur.lastrowid, "status": status}


def send_patient_ready(patient_code: str) -> dict:
    """الدالة الوحيدة التي ترسل للمرضى، ونصها ثابت: لا يمكن أن يظهر فيه اسم دواء."""
    return send("patient_ready", "sms_sim", patient_code, PATIENT_TEMPLATE)
