"""Investigate flagged runs.

python investigate.py run YYYY-MM-DD [SCENARIO]   one run
python investigate.py dev|final                   an evaluation set; run again to resume
python investigate.py show ID                     every step of an investigation
python investigate.py review ID                   approve or reject; only records the decision
"""
import hashlib
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

import psycopg2
from psycopg2.extras import RealDictCursor

import agent
import tools

HERE = Path(__file__).parent


def code_hash():
    """Changes whenever the prompt, tools, views or settings change."""
    files = [HERE / f for f in ("agent.py", "investigate.py", "tools.py", "views.sql")]
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:12]


def setup(conn, schema="agent"):
    """Create the read-only user and the views it can see. Safe to repeat."""
    with conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (tools.READER,))
        if not cur.fetchone():
            cur.execute(f"CREATE ROLE {tools.READER} LOGIN")
        cur.execute(f"ALTER ROLE {tools.READER} PASSWORD %s", (os.environ["AGENT_DB_PASSWORD"],))
        cur.execute((HERE / "views.sql").read_text().replace("{schema}", schema))


def set_case(conn, scenario, day):
    with conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO current_case (scenario_id, run_date) VALUES (%s, %s)
            ON CONFLICT (only_row) DO UPDATE SET scenario_id = excluded.scenario_id,
            run_date = excluded.run_date""", (scenario, day))


def run_case(conn, llm, scenario, day, case_set=None):
    """Investigate one run, saving each step as it happens. Returns the investigation ID."""
    with conn, conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(4404)")  # the views show one case at a time
        if not cur.fetchone()[0]:
            sys.exit("Another investigation is running.")
        cur.execute("SELECT 1 FROM daily_summary WHERE (scenario_id, run_date) = (%s, %s)", (scenario, day))
        if not cur.fetchone():
            sys.exit("That run is not in the database.")
        cur.execute("""INSERT INTO investigations (case_set, scenario_id, run_date, model, code_hash)
            VALUES (%s, %s, %s, %s, %s) RETURNING investigation_id""",
                    (case_set, scenario, day, agent.MODEL, code_hash()))
        number = cur.fetchone()[0]
    set_case(conn, scenario, day)
    started, steps = time.monotonic(), 0

    def record(kind, name, given, output, tokens_in, tokens_out, seconds):
        nonlocal steps
        steps += 1
        with conn, conn.cursor() as cur:
            cur.execute("INSERT INTO investigation_steps VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (number, steps, kind, name, given, output, tokens_in, tokens_out,
                         agent.cost(tokens_in, tokens_out), seconds))

    diagnosis, error = None, None
    try:
        diagnosis = agent.investigate(llm, record)
        status = "done" if diagnosis else "invalid"
    except BaseException as exc:
        status, error = "failed", f"{type(exc).__name__}: {exc}"[:1000]
        key = os.environ.get("GEMINI_API_KEY")
        error = error.replace(key, "<key>") if key else error
        raise
    finally:
        with conn, conn.cursor() as cur:
            cur.execute("""UPDATE investigations i SET status = %s, seconds = %s, diagnosis = %s, error = %s,
                input_tokens = s.i, output_tokens = s.o, cost_usd = s.c
                FROM (SELECT coalesce(sum(input_tokens), 0) i, coalesce(sum(output_tokens), 0) o,
                      coalesce(sum(cost_usd), 0) c FROM investigation_steps WHERE investigation_id = %s) s
                WHERE investigation_id = %s""", (status, time.monotonic() - started,
                                                 json.dumps(diagnosis) if diagnosis else None,
                                                 error, number, number))
            cur.execute("SELECT pg_advisory_unlock(4404)")
    return number


def run_set(conn, llm, name):
    """Investigate each case not finished yet. Stops at the first API error; run again to resume."""
    with conn, conn.cursor() as cur:
        cur.execute("""SELECT c.scenario_id, c.run_date FROM agent_cases c
            WHERE case_set = %s AND NOT EXISTS (SELECT 1 FROM investigations i
                WHERE i.case_set = c.case_set AND i.status IN ('done', 'invalid')
                AND (i.scenario_id, i.run_date) = (c.scenario_id, c.run_date)
                AND (c.case_set = 'final' OR i.code_hash = %s))
            ORDER BY position""", (name, code_hash()))
        todo = cur.fetchall()
        cur.execute("SELECT DISTINCT code_hash FROM investigations WHERE case_set = 'final'")
        used = {h for h, in cur.fetchall()}
    if name == "final" and used - {code_hash()}:
        sys.exit("The final evaluation started with different code. It is frozen; nothing was run.")
    print(f"{name}: {len(todo)} to investigate, code {code_hash()}")
    for i, (scenario, day) in enumerate(todo, 1):
        try:
            number = run_case(conn, llm, scenario, day, name)
        except Exception as exc:
            print(f"Stopped at case {i} ({type(exc).__name__}). Finished cases are saved; "
                  "run the same command to resume.")
            return 1
        print(f"  {i} of {len(todo)}: investigation {number} saved")
    return 0


def fetch(conn, number):
    with conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT * FROM investigations WHERE investigation_id = %s", (number,))
        found = cur.fetchone()
        cur.execute("SELECT * FROM investigation_steps WHERE investigation_id = %s ORDER BY step", (number,))
        steps = cur.fetchall()
    if not found:
        sys.exit("No such investigation.")
    return found, steps


def show(conn, number):
    found, steps = fetch(conn, number)
    for s in steps:
        print(f"--- step {s['step']} {s['kind']} {s['name']} {s['input'] or ''} "
              f"[{s['input_tokens']} in, {s['output_tokens']} out, ${s['cost_usd']:.5f}, {s['seconds']:.1f} s]")
        print(s["output"])
    print(f"--- investigation {number}, run {found['run_date']}: {found['status']}, "
          f"{found['seconds'] or 0:.1f} s, ${found['cost_usd'] or 0:.5f}, decision {found['decision']}")
    print(json.dumps(found["diagnosis"], indent=1))


def review(conn, number, ask=input):
    found, _ = fetch(conn, number)
    if not found["diagnosis"]:
        sys.exit("This investigation has no diagnosis to review.")
    print(f"Run {found['run_date']}\n{json.dumps(found['diagnosis'], indent=1)}")
    answer = ""
    while answer not in ("approve", "reject"):
        answer = ask("Type approve or reject: ").strip().lower()
    note = ask("Note (optional): ").strip() or None
    decision = {"approve": "approved", "reject": "rejected"}[answer]
    with conn, conn.cursor() as cur:
        cur.execute("""UPDATE investigations SET decision = %s, decision_note = %s, decided_at = now()
            WHERE investigation_id = %s""", (decision, note, number))
    print(f"Recorded: {decision}. Nothing else was changed.")


def main(args):
    if not args or args[0] not in ("run", "dev", "final", "show", "review"):
        sys.exit(__doc__)
    conn = psycopg2.connect("")
    setup(conn)
    if args[0] == "run" and len(args) in (2, 3):
        show(conn, run_case(conn, agent.make_llm(), (args[2:] or ["clean"])[0], date.fromisoformat(args[1])))
    elif args[0] in ("dev", "final"):
        return run_set(conn, agent.make_llm(), args[0])
    elif args[0] in ("show", "review") and len(args) == 2:
        {"show": show, "review": review}[args[0]](conn, int(args[1]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
