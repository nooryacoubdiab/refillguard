"""حلقة الوكيل: النموذج اللغوي يستلم هدفاً، ويقرر بنفسه أي أداة يستدعي ومتى، وينتهي بملخص عربي.
الوكيل لا يملك أي أداة تنفّذ طلبية: أقصى ما يفعله propose_order الذي ينتظر موافقة الصيدلي."""
import json
import time
from datetime import datetime

import config
import tools

SYSTEM = """أنت وكيل ذكي يدير توفر الأدوية في صيدلية أردنية. تستلم هدفاً وتقرر بنفسك الخطوات والأدوات.
سياسة العمل:
- ابدأ بأداة check_all_stock لرؤية كل الأصناف دفعة واحدة، ثم عالج فقط الأصناف التي تحتاج إجراءً. وعندما تكون الاستدعاءات مستقلة عن بعضها اطلبها معاً في الدور نفسه لتوفير الوقت. تصرّف بحسب حالة كل صنف: إن احتاج نقلاً للرف فأرسل تنبيه نقل؛ وإن احتاج طلب شراء فاطلب عروض الأسعار، ثم اقرأ العروض وقارنها، ثم جهّز طلبية مقترحة بـ propose_order؛ وإن كان للصنف مرضى مستحقون (due_7d أكبر من صفر) ودواؤهم متوفر فأرسل رسالة جاهزية عامة، ولا تستدعها للأصناف التي لا مستحقين لها.
- لا تطلب كمية أكبر مما تدعمه المقارنة؛ تجنّب عروضاً فيها خطر انتهاء صلاحية، واذكر السبب.
- اعتمد على أرقام الأدوات فقط ولا تخترع أرقاماً.
قواعد صارمة لا تُخالف أبداً:
- لا تقدم نصيحة علاجية ولا جرعة ولا بديلاً دوائياً. إذا لم يتوفر صنف فقل للصيدلي "غير متوفر" فقط.
- قارن المنتج نفسه فقط. أي عرض لمنتج مختلف تعرضه للعلم دون توصية.
- لا تدّعِ أنك أرسلت طلبية: propose_order يضعها بانتظار موافقة الصيدلي فقط.
- في النهاية اكتب ملخصاً عربياً قصيراً: لكل صنف ما فعلته وعلى أي أساس (بالأرقام)، وما ينتظر موافقة الصيدلي."""

DEFAULT_GOAL = ("تأكد أن كل مريض مزمن مستحق للتجديد خلال 7 أيام سيجد دواءه جاهزاً. افحص كل الأصناف، "
                "وتصرّف بحسب حالة كل صنف، وجهّز الطلبيات لموافقة الصيدلي، ثم لخّص بالعربية.")


def llm_ready() -> bool:
    return bool(config.LLM_BASE_URL and config.LLM_API_KEY and config.LLM_MODEL)


def make_client():
    from openai import OpenAI
    return OpenAI(base_url=config.LLM_BASE_URL, api_key=config.LLM_API_KEY)


def _create_with_retry(client, tries=5, wait=20, on_wait=None, **kw):
    """الخدمات المجانية لها حد للطلبات بالدقيقة (429). ننتظر ونعيد المحاولة بدل أن ينهار التشغيل."""
    for i in range(tries):
        try:
            return client.chat.completions.create(**kw)
        except Exception as e:
            limited = getattr(e, "status_code", None) == 429 or "rate limit" in str(e).lower()
            if not limited or i == tries - 1:
                raise
            if on_wait:
                on_wait(wait)
            time.sleep(wait)


def run(goal=None, client=None, model=None, max_steps=60, on_step=None):
    client = client or make_client()
    model = model or config.LLM_MODEL
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": goal or DEFAULT_GOAL}]
    trace = []
    t0 = time.time()
    stats = {"llm_calls": 0, "llm_seconds": 0.0, "wait_seconds": 0}

    def waited(sec):
        stats["wait_seconds"] += sec
        if on_step:
            on_step({"tool": "⏳ الخدمة المجانية وصلت حد الطلبات، انتظار", "args": {"seconds": sec}, "result": {}})

    def summary(final, steps):
        return {"final": final, "trace": trace, "steps": steps, "elapsed_s": round(time.time() - t0, 1), **stats,
                "llm_seconds": round(stats["llm_seconds"], 1)}

    for step in range(max_steps):
        t1 = time.time()
        resp = _create_with_retry(client, on_wait=waited, model=model, messages=msgs, tools=tools.SCHEMAS,
                                  tool_choice="auto", temperature=0)
        stats["llm_calls"] += 1
        stats["llm_seconds"] += time.time() - t1
        m = resp.choices[0].message
        if not m.tool_calls:
            return summary(m.content or "", step + 1)
        msgs.append({"role": "assistant", "content": m.content or "",
                     "tool_calls": [{"id": t.id, "type": "function",
                                     "function": {"name": t.function.name, "arguments": t.function.arguments}}
                                    for t in m.tool_calls]})
        for t in m.tool_calls:
            try:
                args = json.loads(t.function.arguments or "{}")
            except json.JSONDecodeError:
                args = None
            result = tools.call(t.function.name, args) if args is not None else {"error": "وسائط غير صالحة"}
            entry = {"tool": t.function.name, "args": args, "result": result}
            trace.append(entry)
            if on_step:
                on_step(entry)
            msgs.append({"role": "tool", "tool_call_id": t.id, "content": json.dumps(result, ensure_ascii=False)})
    return summary("توقف الوكيل لبلوغ الحد الأقصى للخطوات.", max_steps)


def run_offline(on_step=None):
    """وضع تجريبي بدون نموذج لغوي، للاختبار فقط: سياسة ثابتة بالكود. ليس وكيلاً (الخطوات هنا مبرمجة)."""
    trace, lines = [], []

    def do(name, **args):
        r = tools.call(name, args)
        e = {"tool": name, "args": args, "result": r}
        trace.append(e)
        if on_step:
            on_step(e)
        return r

    for it in [x["name"] for x in do("list_items")["items"]]:
        st = do("check_stock", item=it)
        if st["needs_transfer"]:
            do("send_transfer_alert", item=it, qty=st["transfer_qty"])
            lines.append(f"{it}: تنبيه نقل {st['transfer_qty']} عبوة إلى الرف")
        if st["needs_order"] and st["suggested_order_qty"] > 0:
            q = st["suggested_order_qty"]
            do("request_quotes", item=it, qty=q)
            cmp = do("compare_offers", item=it, qty=q)
            if cmp.get("best"):
                b = cmp["best"]
                do("propose_order", item=it, qty=q, supplier_id=b["supplier_id"],
                   rationale=f"أقل كلفة إجمالية {b['total']} للمنتج نفسه")
                lines.append(f"{it}: طلبية {q} من {b['supplier_id']} بانتظار موافقة الصيدلي")
        do("notify_ready_patients", item=it)
    return {"final": "وضع تجريبي (بدون نموذج لغوي):\n" + "\n".join(lines), "trace": trace, "steps": len(trace)}


# ---------- تسجيل وإعادة تشغيل قرارات وكيل حقيقي (لمن لا يملك مفتاح نموذج لغوي) ----------
RECORD_PATH = config.DATA / "recorded_run.json"


def save_recording(result, model, scenario, path=None):
    """يحفظ استدعاءات الأدوات التي قررها النموذج اللغوي فعلاً في تشغيل حقيقي، مع الملخص النهائي."""
    path = path or RECORD_PATH
    rec = {"model": model, "scenario": scenario, "saved_at": datetime.now().isoformat(timespec="seconds"),
           "final": result["final"], "calls": [{"tool": e["tool"], "args": e["args"]} for e in result["trace"]]}
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def load_recording(path=None):
    path = path or RECORD_PATH
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def replay(rec, on_step=None):
    """ينفّذ نفس استدعاءات الأدوات المسجَّلة على قاعدة البيانات الحالية بدون أي استدعاء للنموذج اللغوي.
    النتائج والطلبات المعلّقة تُحسب من جديد بالأدوات، والقرارات (أي أداة وبأي وسائط) هي قرارات النموذج الأصلي."""
    trace = []
    for c in rec["calls"]:
        result = tools.call(c["tool"], c["args"])
        entry = {"tool": c["tool"], "args": c["args"], "result": result}
        trace.append(entry)
        if on_step:
            on_step(entry)
    return {"final": rec["final"], "trace": trace, "steps": len(trace), "replay": True,
            "model": rec["model"], "saved_at": rec["saved_at"]}
