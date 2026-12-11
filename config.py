"""إعدادات المشروع. القيم الحساسة (المفاتيح) تُقرأ من متغيرات البيئة أو من ملف .env"""
import os
from datetime import date
from pathlib import Path

BASE = Path(__file__).parent


def _load_env_file():
    f = BASE / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()

DATA = BASE / "data"
OUTBOX = Path(os.getenv("RG_OUTBOX", BASE / "outbox"))   # ملفات الطلبيات المعتمدة
DB_PATH = Path(os.getenv("RG_DB", BASE / "refillguard.db"))

# "اليوم" في المحاكاة ثابت حتى تكون النتائج قابلة للتكرار أثناء العرض
SIM_TODAY = date(2026, 12, 5)

# إعدادات النموذج اللغوي (أي خدمة متوافقة مع واجهة OpenAI)
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")

# بريد إلكتروني (اختياري، مجاني مع Gmail بكلمة مرور تطبيقات): تنبيهات حقيقية لبريد الفريق
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_TO = os.getenv("SMTP_TO", "")

# تيليجرام (اختياري، محجوب في الأردن بدون VPN): يُستخدم لإرسال تنبيهات حقيقية لحساب الفريق
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

SUPPLY_DAYS = 30          # مدة صرف عبوة واحدة للمريض المزمن
SHELF_MIN = 2             # أقل كمية مقبولة على الرف
HORIZON_DAYS = 30         # أفق التوقع
SAFETY = 1.2              # هامش أمان
