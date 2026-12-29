# DataPilot

DataPilot checks a daily data pipeline for faults, then an AI agent investigates each flagged run and explains the likely cause. A person approves or rejects every diagnosis.

It is a learning project built on public New York yellow taxi trips. **The faults and the delivery logs are simulated, and the test sets are small.**

## The problem

A pipeline can finish without an error and still load bad data: rows go missing, a column gets renamed, a unit changes. Fixed limits either miss these or flag ordinary quiet days. Once a run is flagged, somebody still has to work out why.

DataPilot splits that into two parts:

1. **Detect:** compare each day with earlier days of the same type, using simple rules.
2. **Explain:** let an agent read the findings, history and logs, and return a diagnosis with quoted evidence.

## Architecture

```mermaid
flowchart LR
    raw[Taxi data, read-only] --> spark[PySpark daily job]
    raw --> inject[Fault injector]
    inject -->|faulty copies| spark
    inject -->|simulated logs| db
    inject -->|true labels| labels[(Label files)]
    spark --> db[(PostgreSQL)]
    db --> detect[Rolling-baseline rules]
    detect -->|findings| db
    db -->|read-only views| agent[LangGraph agent]
    agent <--> gemini[Gemini]
    agent -->|diagnosis and steps| db
    db --> dash[Streamlit dashboard]
    dash -->|approve or reject| db
    labels --> evaluate[Evaluation]
    db --> evaluate
    evaluate -->|totals only| dash
```

| Service | What it does | What it cannot see |
|---|---|---|
| `db` | PostgreSQL with all results | |
| `app` | Processes days and runs the detector | Labels |
| `lab` | Injects faults and scores results | |
| `agent` | Investigates flagged runs | Labels, injector and evaluation files |
| `dashboard` | Shows saved results | Labels, Gemini key |

## Demo

You need Docker with Compose, and nothing else: no data download, `.env` file or API key.

```
docker compose -f docker-compose.demo.yml up --build
```

Open <http://localhost:8502>. Stop it with `Ctrl+C`, then:

```
docker compose -f docker-compose.demo.yml down
```

The demo has its own project name and keeps its database in memory, so it cannot touch a full installation. Review decisions last until you stop it. If port 8502 is taken, set `DASHBOARD_PORT` to another one.

- **Runs:** daily volume with flagged days marked, filters and a table.
- **Incident:** findings, metrics compared with usual, the agent's diagnosis, evidence and steps, and a review form.
- **Evaluation:** both detector versions, the agent against a simple baseline, and limitations.

The dashboard never calls Gemini.

## Full setup

1. Create `.env` in the project folder. It is ignored by git.

   ```
   POSTGRES_USER=datapilot
   POSTGRES_PASSWORD=<choose one>
   POSTGRES_DB=datapilot
   AGENT_DB_PASSWORD=<choose another>
   GEMINI_API_KEY=<your key>
   ```

2. Download the yellow taxi files for January to April 2024 from the [NYC TLC trip record page](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) into `data/raw`, keeping names such as `yellow_tripdata_2024-01.parquet`.

3. Process the real days, then make and process the faulty copies.

   ```
   docker compose build
   docker compose run --rm app python pipeline.py 2024-01-01 2024-04-30
   docker compose run --rm lab python inject.py tune
   docker compose run --rm lab python inject.py test
   docker compose run --rm lab python inject.py april
   docker compose run --rm app python pipeline.py tune
   docker compose run --rm app python pipeline.py test
   docker compose run --rm app python pipeline.py april
   ```

4. Tune the detector on January to March, then score it once on April.

   ```
   docker compose run --rm lab python evaluate.py tune
   docker compose run --rm app python detect.py april
   docker compose run --rm lab python evaluate.py april
   ```

5. Run the agent. This calls Gemini. If it hits a rate limit, run the same command again to resume.

   ```
   docker compose run --rm lab python evaluate_agent.py pick
   docker compose run --rm agent python investigate.py dev
   docker compose run --rm lab python evaluate_agent.py dev
   docker compose run --rm agent python investigate.py final
   docker compose run --rm lab python evaluate_agent.py final
   ```

6. Open the dashboard at <http://localhost:8501>.

   ```
   docker compose up -d dashboard
   ```

The Evaluation page reads `demo/evaluation.json`, which holds this project's saved scores. `docker compose run --rm lab python export_demo.py` rebuilds the demo files, but it needs the saved version 1 report, which is not in the repository. To restore a damaged file, use `git checkout demo`.

### Tests

```
docker compose run --rm app python -m pytest tests
docker compose run --rm agent python -m pytest tests
docker compose -f docker-compose.demo.yml up -d --build
docker compose -f docker-compose.demo.yml exec dashboard python -m pytest -p no:cacheprovider tests
```

The first two need the full setup. The dashboard tests only need the demo.

## Results

**Detector.** Each version was tested on 20 simulated faults plus the month's real days.

| Method | Test month | Precision | Recall | F1 | Clean days wrongly flagged |
|---|---|---|---|---|---|
| Version 1 rules, fixed limits | March | 0.53 | 1.00 | 0.69 | 18 of 31 |
| **Version 2 rules, rolling baseline** | April | **1.00** | 0.80 | **0.89** | **0 of 30** |
| Version 2 ML, experiment | April | 0.86 | 0.30 | 0.44 | 1 of 30 |

The months and faults differ, so versions 1 and 2 are not a like-for-like comparison. Version 1 caught everything partly because it flagged most days.

**Agent.** Scored once on 16 detected April faults and 3 clean days the rules had flagged.

| | Correct cause |
|---|---|
| Agent | 18 of 19 |
| Baseline: finding type mapped to a cause, no LLM | 14 of 19 |

The agent was ahead on missing rows (2 of 2, against 0 of 2) and clean days (2 of 3, against 0 of 3). They tied on the other types. All 41 evidence quotes matched real tool output. An investigation took 16 seconds and cost about $0.003 on average, estimated at paid-tier prices for `gemini-3.5-flash-lite`.

## Design decisions

- **Rules, not ML, in the final detector.** An Isolation Forest was tested. It added no useful findings on the tuning data, so it stayed an experiment.
- **Rolling baseline.** Each day is compared with the median of earlier weekdays or weekend days in the past 28 days. Later days are never used, and a test checks this.
- **Frozen before testing.** Detector settings and the agent's prompt were fixed before their one final run.
- **The agent cannot see the answers.** It runs in its own container without the labels or injector. Its tools use a read-only database user, and views hide scenario names.
- **Limited tools.** At most 8 tool calls. SQL is SELECT only, with 50 rows and 5 seconds at most.
- **Logs are data.** The prompt tells the agent never to follow instructions found in logs.
- **Evidence is checked.** Each quote must appear in the output of the tool it names.
- **A person decides.** Approve and reject only record a decision. Nothing is fixed automatically.

## Limitations

- **Simulated faults and logs.** Every fault except a renamed column leaves a clear log line. Real logs may not, so the agent's score is probably flattering. The baseline does not read logs.
- **Small test sets.** There were 20 detector faults, 4 of each type, and 19 agent runs. One case moves the scores noticeably, and the agent's answers can vary between runs.
- **Missed faults.** The final detector missed 4 of 20: two row losses (5% and 35%) and two small distance errors. The agent only sees what the detector catches.
- **Matching quotes are not proof.** In one correct answer, the agent's reasoning contradicted the numbers.
- **The baseline could be better.** Checking row drops before nulls would have scored 15 of 19.
- **The answers can be rebuilt** from the seeds in `app/inject.py`. They are hidden from the agent, not from readers.
- **No login.** The dashboard is only published on your own computer. Do not expose it as it is.
