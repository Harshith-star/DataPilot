import re

import pytest
from streamlit.testing.v1 import AppTest

import data
from conftest import ROOT

SOURCE = re.compile(r"\b(april|test|tune)-\d\d\b|test cop|original day|simulated|inject|severity|true cause", re.I)


def open_page(name):
    return AppTest.from_file(str(ROOT / name), default_timeout=30).run()


def text_of(page):
    parts = [str(getattr(e, "value", "")) + str(getattr(e, "label", ""))
             for kind in ("title", "header", "subheader", "markdown", "caption", "code", "metric", "info",
                          "error", "success", "expander") for e in getattr(page, kind)]
    parts += [t.value.to_string() for t in page.dataframe]
    parts += [str(o) for s in page.selectbox for o in s.options]
    return "\n".join(parts)


def rows(conn, sql):
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


@pytest.mark.parametrize("name", ["app.py", "runs.py", "incident.py", "evaluation.py", "data_quality.py", "ecommerce.py"])
def test_page_opens_without_errors_or_changes(saved, name):
    tables = ("daily_summary", "findings", "investigations", "investigation_steps")
    before = [rows(saved, f"SELECT * FROM {t} ORDER BY 1, 2, 3") for t in tables]
    page = open_page(name)
    assert not page.exception and not page.error
    assert [rows(saved, f"SELECT * FROM {t} ORDER BY 1, 2, 3") for t in tables] == before


@pytest.mark.parametrize("name, title, dataset", [
    ("runs.py", "Runs", "NYC taxi"), ("incident.py", "Incident", "NYC taxi"),
    ("evaluation.py", "Evaluation", "NYC taxi"), ("data_quality.py", "Data quality", "Olist"), ("ecommerce.py", "Rules vs ML", "Olist")])
def test_each_page_names_its_dataset(saved, name, title, dataset):
    page = open_page(name)
    assert page.title[0].value == title and dataset in page.caption[0].value


def test_runs_filters(saved):
    page = open_page("runs.py")
    assert [m.value for m in page.metric[:2]] == ["121", "6"]
    page.selectbox[0].select("Test copies").run()
    assert [m.value for m in page.metric[:2]] == ["60", "50"]
    page.multiselect[0].select("Flagged").run()
    assert page.metric[0].value == "50" and set(page.dataframe[0].value["status"]) == {"Flagged"}
    page.multiselect[0].set_value(["Not checked"]).run()
    assert "No runs match" in page.info[0].value and not page.exception


def test_incident_never_shows_the_label_or_where_the_run_came_from(saved):
    page = open_page("incident.py")
    page.toggle[0].set_value(False).run()
    options = page.selectbox[0].options
    assert len(options) == 56
    keys = [re.search(r"run (\w{6})", o)[1] for o in options]
    assert len(set(keys)) == 56
    for key in keys:
        page.selectbox[0].set_value(key).run()
        assert not page.exception and not page.error
        found = SOURCE.search(text_of(page))
        assert not found, found


def test_incident_shows_a_run_that_was_not_investigated(saved):
    page = open_page("incident.py")
    page.toggle[0].set_value(False).run()
    label = next(o for o in page.selectbox[0].options if "not investigated" in o)
    page.selectbox[0].set_value(re.search(r"run (\w{6})", label)[1]).run()
    assert any("has not investigated this run" in i.value for i in page.info) and not page.button


@pytest.mark.parametrize("button, decision", [("Approve", "approved"), ("Reject", "rejected")])
def test_review_changes_only_the_decision(saved, button, decision):
    page = open_page("incident.py")
    everything = """SELECT to_jsonb(i) - 'decision' - 'decision_note' - 'decided_at' FROM investigations i
                    ORDER BY investigation_id"""
    before, steps = rows(saved, everything), rows(saved, "SELECT * FROM investigation_steps ORDER BY 1, 2")
    page.text_area[0].set_value("checked *by hand*")
    next(b for b in page.button if b.label == button).click().run()
    assert not page.exception and decision in page.success[0].value
    assert rows(saved, "SELECT decision, decision_note FROM investigations WHERE decided_at IS NOT NULL") == [
        (decision, "checked *by hand*")]
    assert rows(saved, everything) == before
    assert rows(saved, "SELECT * FROM investigation_steps ORDER BY 1, 2") == steps


def test_saved_text_is_never_rendered(saved):
    with saved.cursor() as cur:
        cur.execute("""UPDATE investigations SET diagnosis = jsonb_set(diagnosis, '{explanation}',
            '"![x](http://evil.example/a.png) <b>hi</b> $5"') WHERE diagnosis IS NOT NULL""")
    page = open_page("incident.py")
    shown = next(m.value for m in page.markdown if "evil" in m.value)
    assert "\\!\\[x\\]\\(" in shown and "\\<b\\>" in shown and "\\$5" in shown


def test_investigation_without_a_diagnosis(saved):
    with saved.cursor() as cur:
        cur.execute("""UPDATE investigations SET diagnosis = NULL, status = 'failed', seconds = NULL,
            input_tokens = NULL, output_tokens = NULL, cost_usd = NULL""")
    page = open_page("incident.py")
    assert "no diagnosis" in page.error[0].value and not page.exception and not page.button


@pytest.mark.parametrize("name", ["runs.py", "incident.py"])
def test_empty_database(empty, name):
    page = open_page(name)
    assert page.info and not page.error and not page.exception


@pytest.mark.parametrize("name", ["runs.py", "incident.py"])
def test_database_without_tables(no_tables, name):
    page = open_page(name)
    assert "no DataPilot tables" in page.error[0].value and not page.exception


@pytest.mark.parametrize("name", ["runs.py", "incident.py"])
def test_database_down(monkeypatch, name):
    monkeypatch.setenv("PGHOST", "127.0.0.1")
    page = open_page(name)
    assert "cannot be reached" in page.error[0].value and not page.exception


@pytest.mark.parametrize("content, message", [(None, "missing or damaged"), ("{", "missing or damaged"),
                                              ("{}", "incomplete"), ('{"detector": []}', "incomplete")])
@pytest.mark.parametrize("name, file", [("evaluation", "evaluation"), ("data_quality", "ecommerce"), ("ecommerce", "ecommerce")])
def test_bad_saved_file(monkeypatch, tmp_path, name, file, content, message):
    if content is not None:
        (tmp_path / f"{file}.json").write_text(content)
    monkeypatch.setenv("SAVED_DIR", str(tmp_path))
    page = open_page(f"{name}.py")
    assert message in page.error[0].value and not page.exception


def test_rules_vs_ml_page_shows_the_saved_totals():
    page = open_page("ecommerce.py")
    text = text_of(page)
    assert not page.exception and not page.error
    assert [m.value for m in page.metric[:2]] == ["43%", "26%"]
    for wanted in ("173 of 400", "102 of 400", "17/20", "CC BY-NC-SA 4.0", "Olist", "simulated", "Limitations"):
        assert wanted in text.replace("\\", ""), wanted
    assert "554" not in text  # data quality has its own page


def test_data_quality_page_shows_the_saved_totals():
    page = open_page("data_quality.py")
    text = text_of(page).replace("\\", "")
    assert not page.exception and not page.error
    assert [m.value for m in page.metric] == ["14 of 68", "99,441"]
    assert [len(d.value) for d in page.dataframe] == [14, 6, 54]  # problems, information only, found nothing
    for wanted in ("554", "Information only", "CC BY-NC-SA 4.0", "Olist"):
        assert wanted in text, wanted
    assert "173 of 400" not in text


@pytest.mark.parametrize("rule, message, shown", [
    ("null_pct", "total_amount is 80.00, usually 0.00 over 20 earlier days", "80% of total_amount values are empty, usually 0%"),
    ("null_pct", "Airport_fee is 15.07, usually 4.79 over 20 earlier days", "15.07% of Airport_fee values are empty, usually 4.79%"),
    ("null_pct", "some other wording", "some other wording"),
    ("value_shift", "raw_mean_fare is 21.90, usually 17.85 over 20 earlier days",
     "raw_mean_fare is 21.90, usually 17.85 over 20 earlier days")])
def test_null_findings_are_reworded(rule, message, shown):
    assert data.readable(rule, message) == shown


def test_incident_rewords_nulls_but_not_the_agents_quotes(saved):
    before = rows(saved, "SELECT * FROM findings ORDER BY 1, 2, 3, 4, 5, 6")
    day = rows(saved, "SELECT scenario_id, run_date FROM findings WHERE message LIKE 'total_amount is 80.00%'")[0]
    page = open_page("incident.py")
    page.selectbox[0].set_value(data.run_key(*day)).run()
    assert list(page.dataframe[0].value["What was found"]) == ["80% of total_amount values are empty, usually 0%"]
    assert any("total_amount is 80.00, usually 0.00" in c.value for c in page.code)  # quote and tool output as saved
    assert rows(saved, "SELECT * FROM findings ORDER BY 1, 2, 3, 4, 5, 6") == before


def test_metrics_use_only_earlier_days_of_the_same_type(saved):
    runs = data.load_runs()
    run = runs[(runs["source"] == data.COPY) & (runs["run_date"].astype(str) == "2024-04-10")].iloc[0]
    table, earlier = data.compare(run, runs)
    assert earlier == 20 and list(table.iloc[0][["This run", "Usual", "Change"]]) == ["103,543", "120,234", "-13.9%"]
