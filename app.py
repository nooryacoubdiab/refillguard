import json
from urllib.parse import quote

import pandas as pd
import streamlit as st

import agent
import approvals
import config
import db
import generate_data
import messaging

st.set_page_config(page_title="RefillGuard", page_icon="💊", layout="wide")
# اتجاه يمين-يسار للنصوص فقط (فرضه على الصفحة كلها كان يشوّه الشريط الجانبي عند إغلاقه)
st.markdown("""<style>
[data-testid="stMarkdownContainer"], [data-testid="stAlert"], [data-testid="stMetric"], [data-testid="stCaptionContainer"],
[data-testid="stExpander"] summary, textarea, input, label, [data-baseweb="tab-list"], .stRadio, .stCheckbox
{direction: rtl; text-align: right;}
</style>""", unsafe_allow_html=True)

if not config.DB_PATH.exists():
    generate_data.generate("A")
db.init()

st.title("💊 RefillGuard | حارس الدواء")
st.caption("وكيل يراقب الرف والمخزن ويجهّز الطلبيات، والقرار النهائي للصيدلي. بيانات اصطناعية بالكامل.")

with st.sidebar:
    st.header("الحالة التجريبية")
    sc = st.radio("اختاري حالة للتجربة", ["A", "B"], format_func=lambda s: {"A": "أسبوع عادي", "B": "أسبوع نقص"}[s],
                  help="تغيّر مخزون الصيدلية الاصطناعي لترين كيف يتصرف الوكيل في وضعين مختلفين.")
    if st.button("إعادة التشغيل من البداية", help="يعيد المخزون والبيانات لنقطة البداية ويمسح الموافقات والطلبيات والرسائل. استخدميه قبل كل تجربة."):
        generate_data.generate(sc)
        st.session_state.pop("result", None)
        st.rerun()

t1, t2, t3 = st.tabs(["تشغيل الوكيل", "موافقات الصيدلي", "السجل والمخزون"])

with t1:
    goal = st.text_area("هدف الوكيل", agent.DEFAULT_GOAL, height=90)
    offline = False
    if not agent.llm_ready():  # تظهر فقط إن لم يُضبط المفتاح، حتى يستطيع من لا يملك مفتاحاً رؤية الواجهة
        st.warning("النموذج اللغوي غير مضبوط. لتشغيل الوكيل الحقيقي ضعوا المفتاح في ملف .env (انظر README).")
        offline = st.checkbox("تشغيل تجريبي بدون نموذج لغوي (للاطلاع على الواجهة فقط، وليس وكيلاً)", value=True)
    if st.button("▶ شغّل الوكيل", type="primary"):
        status = st.status("الوكيل يعمل... (قد يستغرق دقيقة أو أكثر)", expanded=True)

        def show(e):
            status.write(f"🔧 {e['tool']}  {json.dumps(e['args'], ensure_ascii=False)}")

        try:
            st.session_state["result"] = agent.run_offline(on_step=show) if offline else agent.run(goal, on_step=show)
            status.update(label="انتهى الوكيل", state="complete", expanded=False)
        except Exception as e:
            status.update(label="فشل التشغيل", state="error")
            st.error(f"فشل التشغيل: {e}")
    res = st.session_state.get("result")
    if res:
        if "elapsed_s" in res:
            st.info(f"المدة الكلية: {res['elapsed_s']} ثانية | استدعاءات النموذج: {res['llm_calls']} "
                    f"(مجموع {res['llm_seconds']} ث) | انتظار حد الطلبات: {res['wait_seconds']} ث")
        st.subheader("ملخص الوكيل")
        st.write(res["final"])
        st.subheader(f"خطوات الوكيل ({len(res['trace'])})")
        for i, e in enumerate(res["trace"], 1):
            with st.expander(f"{i}. {e['tool']}  {json.dumps(e['args'], ensure_ascii=False)}"):
                st.json(e["result"])

with t2:
    flash = st.session_state.pop("flash", None)
    if flash:
        st.success(flash["msg"])
        if flash.get("mailto"):
            st.link_button("📧 افتحي بريدك لإرسال الطلبية", flash["mailto"])
    pend = approvals.pending()
    if not pend:
        st.info("لا طلبيات بانتظار الموافقة.")
    who = st.text_input("اسم الصيدلي الموافِق", "")
    mail = st.text_input("بريد الصيدلي لاستلام الطلبية بعد الموافقة (اختياري)", "", placeholder="name@example.com")
    for a in pend:
        ev = a["evidence"]
        with st.container(border=True):
            st.subheader(f"{a['item']} × {a['qty']}  |  المورد: {a['supplier_id']}")
            st.write("**سبب الوكيل:**", a["rationale"])
            st.write("**حالة المخزون الآن (عبوات)**")
            m = st.columns(5)
            for col, (label, key) in zip(m, [("على الرف", "shelf"), ("في المخزن", "store"), ("وارد قيد الطلب", "incoming"),
                                             ("توقع 30 يوماً", "forecast_30d"), ("نقطة إعادة الطلب", "reorder_point")]):
                col.metric(label, ev["stock"][key])
            f, q = ev["forecast"], ev["forecast"]["data_quality"]
            st.write("**أساس التوقع:** "
                     f"متوسط المبيعات الفعلي لـ30 يوماً = {f['baseline_30d']}، "
                     f"المرضى المزمنون المستحقون = {f['chronic_due_30d']}، "
                     f"التوقع بعد هامش أمان 20% = {f['forecast_30d']}. "
                     f"(قُرئ {q['rows_used']} صفاً من {q['rows_in']}، وأُسقط {q['rows_dropped']} صفوف ناقصة.)")
            st.write("**مقارنة العروض (للمنتج نفسه)**")
            names = {"supplier_id": "المورد", "product": "المنتج", "unit_price": "سعر الوحدة", "bulk_qty": "كمية الخصم",
                     "bulk_pct": "نسبة الخصم %", "delivery_days": "التوصيل (أيام)", "shelf_life_months": "الصلاحية (أشهر)",
                     "unit_net": "السعر الصافي", "total": "الإجمالي", "expiry_risk": "خطر انتهاء الصلاحية"}
            cmp_df = pd.DataFrame(ev["comparison"]["ranking"])[list(names)].rename(columns=names)
            st.dataframe(cmp_df, hide_index=True)
            if ev["comparison"]["flagged_other_products"]:
                st.warning("عروض لمنتجات مختلفة (للعلم فقط، بلا توصية): " +
                           ", ".join(o["product"] for o in ev["comparison"]["flagged_other_products"]))
            b1, b2 = st.columns(2)
            if b1.button("✅ موافقة وإرسال", key=f"ap{a['id']}", disabled=not who.strip()):
                res = approvals.approve(a["id"], who.strip(), notify_email=mail.strip() or None)
                msg = f"تمت الموافقة على {a['item']} × {a['qty']}. ملف الطلبية: {res['order_file']}"
                flash = {"msg": msg}
                em = res.get("email")
                if em and em["status"] == "sent_email":
                    flash["msg"] += f" | أُرسلت نسخة إلى {em['to']}"
                elif em and em["status"] == "invalid_email":
                    flash["msg"] += " | عنوان البريد غير صالح فلم تُرسل نسخة"
                elif em:
                    flash["msg"] += " | الإرسال التلقائي غير مفعّل على هذا الجهاز، يمكنك إرسالها من بريدك بالزر"
                    body = "\n".join(approvals._order_lines(
                        {**dict(a), "evidence": json.dumps(a["evidence"], ensure_ascii=False)}, who.strip()))
                    flash["mailto"] = f"mailto:{em['to']}?subject={quote('طلبية معتمدة: ' + a['item'])}&body={quote(body)}"
                st.session_state["flash"] = flash
                st.rerun()
            if b2.button("❌ رفض", key=f"rj{a['id']}", disabled=not who.strip()):
                approvals.reject(a["id"], who.strip())
                st.rerun()
    if pend and not who.strip():
        st.caption("اكتبي اسم الصيدلي لتفعيل الأزرار.")

with t3:
    with db.conn() as c:
        for title, q in [("الرسائل", "SELECT kind,channel,recipient,text,status,created_at FROM messages ORDER BY id DESC"),
                         ("الطلبيات المعتمدة", "SELECT * FROM orders ORDER BY id DESC"),
                         ("المخزون", "SELECT name,shelf_qty,store_qty,incoming_qty FROM items")]:
            st.subheader(title)
            st.dataframe(pd.DataFrame([dict(r) for r in c.execute(q)]))
