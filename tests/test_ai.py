"""AI assistant with a mocked Anthropic client: role-scoped tools, server-side tool gate,
figure grounding, proposed actions confirmed through normal endpoints, audit."""
import json
from datetime import date
from types import SimpleNamespace as NS

import pytest

from balseva.models import AiAction, AiAudit, AuditLog, PaymentSubmission
from balseva.services import ai
from balseva.services.payments import record_payment, submit_collection

from .conftest import login


def text(t):
    return NS(type="text", text=t)


def tool(name, args, id_="tu1"):
    return NS(type="tool_use", name=name, input=args, id=id_)


class FakeClient:
    """Replays scripted responses; records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.beta = NS(messages=NS(create=self.create))

    def __call__(self):
        return self

    def create(self, **kw):
        self.requests.append(kw)
        content, stop = self.script.pop(0)
        return NS(content=content, stop_reason=stop)


@pytest.fixture
def fake(app):
    holder = {}

    def use(script):
        holder["c"] = FakeClient(script)
        ai.set_client_factory(holder["c"])
        return holder["c"]
    yield use
    ai.set_client_factory(None)


def user(world, key):
    return world["users"][key]


def test_not_configured(app, world, db, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    ai.set_client_factory(None)
    res = ai.ask(user(world, "admin"), "Who owes fees?")
    assert res.status == "not_configured" and "not set up" in res.answer
    assert db.session.scalar(db.select(AiAudit)).status == "not_configured"


def test_tool_sets_per_role(world):
    staff = set(ai.allowed_tools(user(world, "admin")))
    assert {"collections", "unpaid_students", "income_vs_expenditure", "propose_action"} <= staff
    assert "my_students" not in staff
    acct = set(ai.allowed_tools(user(world, "accountant")))
    assert "collections" in acct and "propose_action" not in acct
    drv = set(ai.allowed_tools(user(world, "driver1")))
    assert drv == {"my_students", "my_pending_fees", "my_submissions"}


def test_driver_tools_are_scoped_and_server_gated(world, db):
    d1 = user(world, "driver1")
    out = ai.execute(d1, "my_students", {})
    assert [r[0] for r in out["rows"]] == ["Asha Synthetic"]  # never Bilal (other bus)
    for name in ("collections", "unpaid_students", "income_vs_expenditure", "propose_action"):
        assert "error" in ai.execute(d1, name, {})  # even if the model asks for it


def test_pending_fees_answer_with_table_and_audit(world, db, fake):
    c = fake([([tool("unpaid_students", {"bus": "Bus A"})], "tool_use"),
              ([text("1 student on Bus A owes fees: Asha Synthetic, Rs 7,200.00 as of today.")], "end_turn")])
    res = ai.ask(user(world, "admin"), "Which students on Bus A have pending fees?")
    assert res.status == "ok" and "Rs 7,200.00" in res.answer
    t = res.tables[0]
    assert t["columns"][0] == "Student" and t["rows"][0][0] == "Asha Synthetic" and t["rows"][0][4] == "7200.00"
    req = c.requests[0]
    assert req["model"] == "claude-sonnet-5-5" and {x["name"] for x in req["tools"]} == set(ai.allowed_tools(user(world, "admin")))
    assert req["fallbacks"] == "default"
    # tool result is sent back; the assistant turn is passed back unchanged
    assert c.requests[1]["messages"][1]["role"] == "assistant"
    assert c.requests[1]["messages"][2]["content"][0]["type"] == "tool_result"
    a = db.session.scalar(db.select(AiAudit))
    calls = json.loads(a.tool_calls)
    assert calls == [{"name": "unpaid_students", "args": {"bus": "Bus A"}, "rows": 1, "error": None}]
    assert a.answer == res.answer and a.status == "ok"


def test_prompt_caching_and_usage_recorded(world, db, fake, client):
    c = fake([([tool("unpaid_students", {"bus": "Bus A"})], "tool_use"),
              ([text("Asha Synthetic owes Rs 7,200.00 as of today.")], "end_turn")])
    u1 = NS(input_tokens=1900, output_tokens=80, cache_read_input_tokens=0, cache_creation_input_tokens=1500)
    u2 = NS(input_tokens=300, output_tokens=40, cache_read_input_tokens=1800, cache_creation_input_tokens=200)
    script = [u1, u2]
    orig = c.create
    c.beta.messages.create = lambda **kw: NS(**{**vars(orig(**kw)), "usage": script.pop(0)})
    ai.ask(user(world, "admin"), "Who owes on Bus A?")
    r0, r1 = c.requests
    # stable SYSTEM carries the breakpoint; the dated context comes after it; the conversation is auto-cached
    assert r0["system"][0]["cache_control"] == {"type": "ephemeral"} and "Today is" not in r0["system"][0]["text"]
    assert "Today is" in r0["system"][1]["text"] and "cache_control" not in r0["system"][1]
    assert r0["cache_control"] == {"type": "ephemeral"}
    assert r0["system"] == r1["system"] and r0["tools"] == r1["tools"]
    a = db.session.scalar(db.select(AiAudit))
    assert (a.api_calls, a.input_tokens, a.output_tokens, a.cache_read_tokens, a.cache_write_tokens) == (2, 2200, 120, 1800, 1700)
    usd = ai.cost_usd("claude-sonnet-5-5", 2200, 120, 1800, 1700)
    assert abs(usd - (2200 * 2 + 120 * 10 + 1800 * 0.1 + 1700 * 2.5) / 1e6) < 1e-12
    m = ai.month_usage(a.created_at.date(), a.created_at.date())
    assert m["questions"] == 1 and abs(m["usd"] - usd) < 1e-12
    login(client, world["users"]["admin"].username)
    page = client.get("/ai/audit").get_data(as_text=True)
    assert "AI usage this month: 1 questions" in page


def test_ungrounded_figures_are_withheld(world, db, fake):
    fake([([tool("unpaid_students", {})], "tool_use"),
          ([text("Total due is Rs 9,999 across students.")], "end_turn")])
    res = ai.ask(user(world, "admin"), "How much is due?")
    assert res.status == "ungrounded" and "9,999" not in res.answer and res.tables
    assert "Rs 9,999" in db.session.scalar(db.select(AiAudit)).ungrounded
    fake([([text("You collected Rs 50,000 this month.")], "end_turn")])  # no tools at all
    res = ai.ask(user(world, "admin"), "Collections?")
    assert res.status == "ungrounded" and res.answer == "I don't have that data."


def test_grounding_accepts_totals_from_tools():
    assert ai.ungrounded_figures("Due Rs 7,200 and Rs 150.50", [{"summary": {"total": "7200.00"}, "rows": [["150.50"]]}]) == []
    assert ai.ungrounded_figures("Due ₹7,201", [{"total": "7200.00"}]) == ["₹7,201"]


def test_action_is_only_proposed_then_confirmed_via_normal_endpoint(world, db, fake, client):
    sub = submit_collection(user(world, "driver1"), world["a"], 1200, "cash", paid_on=date(2026, 11, 14))
    db.session.commit()
    fake([([tool("propose_action", {"kind": "approve_submission", "submission_id": sub.id})], "tool_use"),
          ([text(f"I've prepared approval of submission {sub.id}; please confirm on the card.")], "end_turn")])
    res = ai.ask(user(world, "admin"), f"approve submission {sub.id}")
    db.session.commit()
    act = res.actions[0]
    assert act.kind == "approve_submission" and act.status == "proposed"
    assert db.session.get(PaymentSubmission, sub.id).status == "pending"  # nothing executed
    login(client, "office")
    r = client.post(f"/approvals/{sub.id}/approve", data={"amount": "1200", "ai_action_id": str(act.id)})
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(PaymentSubmission, sub.id).status == "approved"
    a = db.session.get(AiAction, act.id)
    assert a.status == "confirmed" and a.confirmed_by_id == user(world, "admin").id and "receipt" in a.result
    assert db.session.scalar(db.select(AuditLog).where(AuditLog.summary.like("AI-proposed action confirmed%")))


def test_driver_cannot_trigger_actions(world, db, fake, client):
    sub = submit_collection(user(world, "driver1"), world["a"], 500, "cash")
    db.session.commit()
    fake([([tool("propose_action", {"kind": "approve_submission", "submission_id": sub.id})], "tool_use"),
          ([text("I can't do that.")], "end_turn")])
    res = ai.ask(user(world, "driver1"), "approve my submission")
    assert res.actions == [] and "error" in json.loads(res.audit.tool_calls)[0]
    login(client, "driver1")
    assert client.post(f"/approvals/{sub.id}/approve", data={"amount": "500"}).status_code == 403


def test_accountant_tools_cover_reports(world, db, fake):
    record_payment(world["a"], 1200, "upi", reference="U", paid_on=date(2026, 11, 3))
    acct = user(world, "accountant")
    out = ai.execute(acct, "collections", {"start_date": "2026-11-01", "end_date": "2026-11-30"})
    assert out["summary"]["total"] == "1200.00" and out["summary"]["by_mode"] == {"UPI": "1200.00"}
    assert ai.execute(acct, "income_vs_expenditure", {"month": "2026-11"})["summary"]["income"] == "1200.00"
    for name in ("expenses", "mileage", "fuel_spend_ranking", "pending_submissions", "held_credit_cases",
                 "student_history"):
        out = ai.execute(acct, name, {"name": "Asha"} if name == "student_history" else {})
        assert "rows" in out, (name, out)


def test_web_panel_and_audit_viewer(world, db, fake, client):
    fake([([text("I don't have that data.")], "end_turn")])
    login(client, "office")
    html = client.post("/ai/ask", data={"q": "What is the weather?"}).get_data(as_text=True)
    assert "I don&#39;t have that data." in html
    assert "What is the weather?" in client.get("/ai/audit").get_data(as_text=True)
    login(client, "driver1")
    assert client.get("/ai/").status_code == 200
    assert client.get("/ai/audit").status_code == 403
