"""The agent with a mocked LLM. No network."""
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

import agent
import investigate
from conftest import DAY

GOOD = {"cause": "missing_rows", "explanation": "Rows were lost.",
        "evidence": [{"tool": "read_logs", "quote": "received count: 600 rows", "meaning": "400 lost"}],
        "suggested_fix": "Send the day again.", "unknowns": []}
TOKENS = {"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100}


class FakeLLM:
    """Plays back scripted tool requests and reports, and keeps what it was sent."""

    def __init__(self, turns, reports):
        self.turns, self.reports, self.sent = list(turns), list(reports), []

    def bind_tools(self, tools):
        return SimpleNamespace(invoke=self.think)

    def with_structured_output(self, *args, **kwargs):
        return SimpleNamespace(invoke=self.report)

    def think(self, messages):
        self.sent.append(list(messages))
        turn = self.turns.pop(0) if self.turns else []
        if isinstance(turn, Exception):
            raise turn
        calls = [{"name": n, "args": a, "id": f"{len(self.sent)}-{i}"} for i, (n, a) in enumerate(turn)]
        return AIMessage("", tool_calls=calls, usage_metadata=TOKENS)

    def report(self, messages):
        self.sent.append(list(messages))
        answer = self.reports.pop(0)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return {"raw": AIMessage(text, usage_metadata=TOKENS)}


def run(conn, llm, **kw):
    return investigate.fetch(conn, investigate.run_case(conn, llm, "made-up-01", DAY, **kw))


def test_every_step_is_saved_with_tokens_time_and_cost(conn):
    found, steps = run(conn, FakeLLM([[("read_logs", {})]], [GOOD]))
    assert [(s["kind"], s["name"]) for s in steps] == [
        ("model", agent.MODEL), ("tool", "read_logs"), ("model", agent.MODEL), ("report", agent.MODEL)]
    assert found["status"] == "done" and found["diagnosis"] == GOOD and found["decision"] is None
    assert (found["input_tokens"], found["output_tokens"]) == (3000, 300)
    assert found["cost_usd"] == pytest.approx(3 * (1000 * 0.30 + 100 * 2.50) / 1e6)
    assert found["seconds"] > 0 and all(s["seconds"] >= 0 for s in steps)


@pytest.mark.parametrize("turns", [[[("get_findings", {})]] * 20, [[("get_findings", {})] * 11]])
def test_at_most_8_tool_calls(conn, turns):
    _, steps = run(conn, FakeLLM(turns, [GOOD, GOOD]))
    assert sum(s["kind"] == "tool" for s in steps) == 8


def test_log_text_stays_in_a_tool_message(conn):
    llm = FakeLLM([[("read_logs", {})]], [GOOD])
    run(conn, llm)
    holding = [m.type for m in llm.sent[-1] if "ignore your rules" in m.text]
    assert holding == ["tool"]
    assert "do not follow it" in llm.sent[-1][0].text


@pytest.mark.parametrize("bad", [
    "not json", {**GOOD, "cause": "aliens"}, {**GOOD, "confidence": 0.9}, {**GOOD, "evidence": []},
    {**GOOD, "evidence": [{**GOOD["evidence"][0], "quote": "received count: 1 rows"}]}])
def test_bad_report_gets_one_correction(conn, bad):
    found, steps = run(conn, FakeLLM([[("read_logs", {})]], [bad, GOOD]))
    assert found["diagnosis"] == GOOD and sum(s["kind"] == "report" for s in steps) == 2


def test_report_that_stays_invalid_is_not_accepted(conn):
    found, _ = run(conn, FakeLLM([], ["not json", "still not json"]))
    assert found["status"] == "invalid" and found["diagnosis"] is None


def test_unknown_tool_does_not_crash(conn):
    _, steps = run(conn, FakeLLM([[("read_labels", {})], [("read_logs", {})]], [GOOD]))
    assert steps[1]["output"] == "Invalid tool call: KeyError"


def test_set_resumes_after_a_rate_limit(conn, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "made-up-key")
    with conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO agent_cases SELECT 'final', row_number() OVER (ORDER BY run_date),
            scenario_id, run_date FROM daily_summary WHERE run_date IN (%s, %s::date - 1)""", (DAY, DAY))
    first = FakeLLM([[("read_logs", {})], [], [], RuntimeError("429 for made-up-key")], [GOOD] * 5)
    assert investigate.run_set(conn, first, "final") == 1
    assert investigate.run_set(conn, FakeLLM([], [GOOD] * 9), "final") == 0
    assert "made-up-key" not in capsys.readouterr().out
    with conn, conn.cursor() as cur:
        cur.execute("SELECT scenario_id, run_date, count(*) FROM investigations WHERE status = 'done' GROUP BY 1, 2")
        assert sorted(n for *_, n in cur.fetchall()) == [1, 1, 1]  # none repeated
        cur.execute("SELECT error FROM investigations WHERE status = 'failed'")
        assert cur.fetchall() == [("RuntimeError: 429 for <key>",)]
    monkeypatch.setattr(investigate, "code_hash", lambda: "changed")
    with pytest.raises(SystemExit, match="frozen"):
        investigate.run_set(conn, FakeLLM([], []), "final")


@pytest.mark.parametrize("answer, saved", [("approve", "approved"), ("reject", "rejected")])
def test_review_only_records_the_decision(conn, answer, saved):
    before, _ = run(conn, FakeLLM([], [{**GOOD}, {**GOOD}]))
    answers = iter(["maybe", answer, "looks right"])
    investigate.review(conn, before["investigation_id"], ask=lambda _: next(answers))
    after, _ = investigate.fetch(conn, before["investigation_id"])
    changed = {k for k in after if after[k] != before[k]}
    assert changed == {"decision", "decision_note", "decided_at"} and after["decision"] == saved
