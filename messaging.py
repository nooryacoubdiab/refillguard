"""إرسال الرسائل. كل رسالة تُسجَّل في قاعدة البيانات. تنبيهات الفريق تُرسل فعلياً بالبريد (أو تيليجرام) إن كان مُعدّاً.
رسائل المرضى والموردين محاكاة فقط (لا تُرسل خارج النظام) حتى لا تكون هناك كلفة أو بيانات حقيقية."""
from datetime import datetime

import re
import smtplib
from email.message import EmailMessage

import requests

import config
import db

TELEGRAM_KINDS = {"transfer_alert", "rfq", "order", "approval_needed"}
PATIENT_TEMPLATE = "طلبك جاهز للاستلام من الصيدلية."   # لا يحتوي اسم الدواء عمداً


def telegram_ready() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID)


def email_ready() -> bool:
    return bool(config.SMTP_USER and config.SMTP_PASSWORD and config.SMTP_TO)


def smtp_ready() -> bool:
    """حساب الإرسال (الراسل) مضبوط. عنوان المستلم يُدخله الصيدلي في الواجهة."""
    return bool(config.SMTP_USER and config.SMTP_PASSWORD)


def valid_email(x: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", x or ""))


def send_to(to: str, subject: str, body: str, kind: str = "order_email") -> dict:
    """بريد للصيدلي على العنوان الذي أدخله. إن لم يكن الراسل مضبوطاً يُسجَّل فقط ويُعرض رابط mailto في الواجهة."""
    if not valid_email(to):
        return {"status": "invalid_email"}
    status = "logged_no_smtp"
    if smtp_ready():
        try:
            status = _send_email(kind, body, to=to, subject=subject)
        except Exception as e:
            status = f"email_error_{type(e).__name__}"
    with db.conn() as c:
        c.execute("INSERT INTO messages(kind,channel,recipient,text,status,created_at) VALUES(?,?,?,?,?,?)",
                  (kind, "email", to, body, status, datetime.now().isoformat(timespec="seconds")))
    return {"status": status}


def _send_email(kind: str, text: str, to: str = None, subject: str = None) -> str:
    msg = EmailMessage()
    msg["Subject"] = subject or f"RefillGuard: {kind}"
    msg["From"], msg["To"] = config.SMTP_USER, (to or config.SMTP_TO)
    msg.set_content(text)
    with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as s:
        s.login(config.SMTP_USER, config.SMTP_PASSWORD)
        s.send_message(msg)
    return "sent_email"


def send(kind: str, channel: str, recipient: str, text: str) -> dict:
    status = "logged"
    if kind in TELEGRAM_KINDS and email_ready():
        try:
            status = _send_email(kind, text)
        except Exception as e:  # الشبكة قد تفشل أثناء العرض؛ لا نوقف النظام
            status = f"email_error_{type(e).__name__}"
    elif kind in TELEGRAM_KINDS and telegram_ready():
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
