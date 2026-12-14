import json
import os
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest

import agent
import approvals
import config
import db
import generate_data
import messaging
import tools


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "")
    generate_data.generate("A")


def test_messy_files_are_unified():
    df, rep = tools.load_sales()
    assert rep["rows_dropped"] > 0
    assert df.key.nunique() == 12


def test_forecast_uses_data_not_fixed_number():
    f = tools.forecast_demand("Amlodipine 5mg tab")
    assert f["baseline_30d"] > 0 and f["forecast_30d"] >= f["chronic_due_30d"]


def test_stock_decisions_scenario_a():
    assert tools.check_stock("Atorvastatin 20mg tab")["needs_transfer"]
    assert tools.check_stock("Metformin 850mg tab")["needs_order"]
    assert not tools.check_stock("Amlodipine 5mg tab")["needs_order"]


def test_compare_only_same_product_and_flags_others():
    c = tools.compare_offers("Amlodipine 5mg tab", 20)
    assert all("10MG" not in r["product"] for r in c["ranking"])
    assert any("10MG" in o["product"] for o in c["flagged_other_products"])


def test_expiry_risk_flagged():
    c = tools.compare_offers("Levothyroxine 50mcg tab", 500)
    assert all(r["expiry_risk"] for r in c["ranking"])


def test_propose_does_not_execute():
    r = tools.propose_order("Metformin 850mg tab", 15, "big", "اختبار")
    assert r["status"] == "pending"
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
        assert c.execute("SELECT incoming_qty FROM items WHERE name='Metformin 850mg tab'").fetchone()[0] == 0


def test_propose_rejects_supplier_without_same_product():
    r = tools.call("propose_order", {"item": "Metformin 850mg tab", "qty": 5, "supplier_id": "nobody", "rationale": "x"})
    assert "error" in r


def test_human_approval_executes_and_updates():
    aid = tools.propose_order("Metformin 850mg tab", 15, "big", "اختبار")["approval_id"]
    assert len(approvals.pending()) == 1
    approvals.approve(aid, "صيدلي تجريبي")
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
        assert c.execute("SELECT incoming_qty FROM items WHERE name='Metformin 850mg tab'").fetchone()[0] == 15
    assert approvals.approve(aid, "x").get("error")


def test_rejection_executes_nothing():
    aid = tools.propose_order("Metformin 850mg tab", 15, "big", "اختبار")["approval_id"]
    approvals.reject(aid, "صيدلي")
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_agent_has_no_execution_tool():
    assert not {"approve", "execute_approval", "send_order"} & set(tools.REGISTRY)


def test_patient_message_has_no_drug_name():
    tools.notify_ready_patients("Bisoprolol 5mg tab")
    with db.conn() as c:
        texts = [r[0] for r in c.execute("SELECT text FROM messages WHERE kind='patient_ready'")]
    assert texts and all(t == messaging.PATIENT_TEMPLATE for t in texts)


def _call(name, **args):
    return NS(id=f"c{name}", function=NS(name=name, arguments=json.dumps(args)))


class FakeClient:
    """نموذج لغوي مزيّف بسيناريو مكتوب مسبقاً، لاختبار حلقة الوكيل فقط."""
    def __init__(self, script):
        self.script = list(script)
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        return NS(choices=[NS(message=self.script.pop(0))])


def test_agent_loop_runs_tools_and_stops_for_approval():
    client = FakeClient([
        NS(content=None, tool_calls=[_call("check_stock", item="Metformin 850mg tab")]),
        NS(content=None, tool_calls=[_call("compare_offers", item="Metformin 850mg tab", qty=15)]),
        NS(content=None, tool_calls=[_call("propose_order", item="Metformin 850mg tab", qty=15,
                                           supplier_id="big", rationale="أقل كلفة")]),
        NS(content="تم تجهيز الطلبية وهي بانتظار موافقة الصيدلي.", tool_calls=None),
    ])
    out = agent.run(client=client, model="fake")
    assert [e["tool"] for e in out["trace"]] == ["check_stock", "compare_offers", "propose_order"]
    assert len(approvals.pending()) == 1
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_agent_survives_bad_tool_call():
    client = FakeClient([NS(content=None, tool_calls=[_call("check_stock", item="غير موجود")]),
                         NS(content="انتهى", tool_calls=None)])
    out = agent.run(client=client, model="fake")
    assert "error" in out["trace"][0]["result"]


def test_offline_demo_runs():
    out = agent.run_offline()
    assert any(e["tool"] == "propose_order" for e in out["trace"])


def test_order_file_created_only_on_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "OUTBOX", tmp_path / "out")
    aid = tools.propose_order("Metformin 850mg tab", 15, "big", "اختبار")["approval_id"]
    assert not (tmp_path / "out").exists()
    res = approvals.approve(aid, "صيدلي تجريبي")
    text = open(res["order_file"], encoding="utf-8").read()
    assert "Metformin 850mg tab" in text and "صيدلي تجريبي" in text


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    calls = {"n": 0}

    class Limited(Exception):
        status_code = 429

    def create(**kw):
        calls["n"] += 1
        if calls["n"] < 3:
            raise Limited("rate limit")
        return NS(choices=[NS(message=NS(content="تم", tool_calls=None))])

    client = NS(chat=NS(completions=NS(create=create)))
    assert agent.run(client=client, model="fake")["final"] == "تم"
    assert calls["n"] == 3


def test_check_all_stock_matches_single_checks():
    allr = tools.check_all_stock()["items"]
    assert len(allr) == 12
    one = tools.check_stock("Metformin 850mg tab")
    row = next(r for r in allr if r["item"] == "Metformin 850mg tab")
    assert row["needs_order"] == one["needs_order"] and row["suggested_order_qty"] == one["suggested_order_qty"]
    assert sum(r["due_7d"] for r in allr) > 0


def test_run_reports_timing_and_waits(monkeypatch):
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    n = {"c": 0}

    class Limited(Exception):
        status_code = 429

    def create(**kw):
        n["c"] += 1
        if n["c"] == 1:
            raise Limited("rate limit")
        return NS(choices=[NS(message=NS(content="تم", tool_calls=None))])

    out = agent.run(client=NS(chat=NS(completions=NS(create=create))), model="fake")
    assert out["wait_seconds"] == 20 and out["llm_calls"] == 1 and "elapsed_s" in out


def test_recording_replay_reproduces_pending_orders(tmp_path):
    client = FakeClient([
        NS(content=None, tool_calls=[_call("compare_offers", item="Metformin 850mg tab", qty=15)]),
        NS(content=None, tool_calls=[_call("propose_order", item="Metformin 850mg tab", qty=15,
                                           supplier_id="big", rationale="أقل كلفة")]),
        NS(content="ملخص", tool_calls=None),
    ])
    res = agent.run(client=client, model="fake-model")
    path = tmp_path / "rec.json"
    agent.save_recording(res, "fake-model", "A", path=path)
    generate_data.generate("A")                       # تصفير القاعدة كأننا على جهاز آخر
    assert approvals.pending() == []
    out = agent.replay(agent.load_recording(path))
    assert out["replay"] and out["final"] == "ملخص" and out["model"] == "fake-model"
    assert [p["item"] for p in approvals.pending()] == ["Metformin 850mg tab"]


def test_alerts_are_only_logged_when_telegram_not_configured():
    assert messaging.send("transfer_alert", "staff", "s", "نص")["status"] == "logged"
    assert messaging.send("patient_ready", "sms_sim", "P001", "x")["status"] == "logged"
