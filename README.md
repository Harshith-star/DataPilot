# DataPilot

DataPilot checks a daily data pipeline for faults, uses an AI agent to explain each flagged run, and leaves the final decision to a person.

![Incident page for 30 April 2024: the detector found that 1.96% of rows are exact copies, and the agent explains that part 11 of 12 was sent twice after a timeout](docs/screenshots/incident.png)

## Key results

This is a learning project with two experiments. **All faults and delivery logs are simulated, and the taxi test sets are small.**

| Experiment | Data | Question | Result on unseen data |
|---|---|---|---|
| **Detect bad daily loads** | New York yellow taxi trips | Can a rolling baseline spot bad days? | 16 of 20 faults caught, 0 of 30 clean days wrongly flagged |
| **Explain them** | The same runs, with simulated logs | Can an LLM agent name the cause? | 18 of 19 correct, against 14 of 19 for a simple baseline |
| **Find faulty orders** | Brazilian online orders from Olist | Does Isolation Forest beat simple rules? | No: rules caught 43% of 400 faults, the forest 26% |

Isolation Forest was evaluated on both datasets. It did not improve either detector, so neither final detector uses it.

## How it works

A pipeline can finish without an error and still load bad data: rows go missing, a column gets renamed, a unit changes. Someone then has to notice, and work out why.

1. **Detect.** Each day is compared with earlier days of the same type, using simple statistics.
2. **Explain.** An agent reads the findings, history and logs, then returns a diagnosis with quoted evidence.
3. **Review.** A person approves or rejects the diagnosis. This only records a decision; nothing is fixed automatically.

```mermaid
flowchart LR
    raw[Taxi data, read-only] --> spark[PySpark daily job]
    raw --> inject[Fault injector]
    inject -->|faulty copies| spark
    inject -->|simulated logs| db
    inject -->|true labels| labels[(Label files)]
    spark --> db[(PostgreSQL)]
    db --> detect[Rolling-baseline detector]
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

The order experiment is separate. It shares the database server and the dashboard, but has its own code, tables and labels, and no agent.

```mermaid
flowchart LR
    olist[Olist files, read-only] --> load[PySpark load]
    load --> tables[(olist schema)]
    tables --> quality[Quality checks]
    tables --> copies[Fault injector]
    copies -->|mixed orders, no labels| detectors[Rules and Isolation Forest]
    copies -->|true labels| labels2[(Label files)]
    tables -->|2017 orders| detectors
    detectors -->|scores| compare[Comparison]
    labels2 --> compare
    quality -->|totals only| dash2[Dashboard]
    compare -->|totals only| dash2
```

Each part runs in its own container and sees only what it needs:

| Service | What it does | What it cannot see |
|---|---|---|
| `db` | PostgreSQL with all results | |
| `app` | Processes days and runs the detector | Labels |
| `lab` | Injects faults and scores results | |
| `agent` | Investigates flagged runs | Labels, injector and evaluation files |
| `dashboard` | Shows saved results | Labels, Gemini key |
| `ecommerce` | Loads and checks Olist data, scores orders | Labels |
| `ecommerce-lab` | Injects order faults and compares detectors | |

## Tech stack

| Area | Tools |
|---|---|
| Data processing | Python 3.11, PySpark 3.5, pandas 2.2 |
| Storage | PostgreSQL 16 |
| ML evaluation | scikit-learn 1.6 |
| Agent | LangGraph 1.3, Gemini (`gemini-3.5-flash-lite`) |
| Dashboard | Streamlit 1.69, Altair 5.5 |
| Running and testing | Docker Compose, pytest |

## Quick demo

You need Docker with Compose, and nothing else: no data download, `.env` file or API key. In the project folder, run:

```
docker compose -f docker-compose.demo.yml up --build
```

Open <http://localhost:8502>. Stop it with `Ctrl+C`, then:

```
docker compose -f docker-compose.demo.yml down
```

The demo has its own project name and keeps its database in memory, so it cannot touch a full installation. Review decisions last until you stop it. If port 8502 is taken, set `DASHBOARD_PORT` to another one.

## Dashboard

The sidebar groups the pages by dataset. The dashboard only shows saved results and never calls Gemini. Click an image to see it full size.

### NYC Taxi

**Runs:** daily volume with flagged days marked, plus filters and a table.

![Runs page: rows received per day from January to April 2024, with 6 of 121 original days marked as flagged](docs/screenshots/runs.png)

**Incident:** below the diagnosis shown at the top of this README come its evidence, every agent step and a review form.

<img src="docs/screenshots/incident-evidence.png" width="640" alt="Incident page: three evidence quotes that match saved tool output, nine agent steps, and a review form with Approve and Reject buttons">

**Evaluation, detector:** version 2 wrongly flagged no clean days, but caught fewer faults than version 1.

![Evaluation page: version 2 rules flagged 0 of 30 clean days and caught 80% of faults with 100% precision, with a chart of faults caught by type for both versions](docs/screenshots/evaluation-detector.png)

**Evaluation, agent:** the agent beat the baseline on missing rows and clean days, and tied on the rest.

![Evaluation page: the agent named the correct cause in 18 of 19 runs and the baseline in 14 of 19, with a chart by type of cause](docs/screenshots/evaluation-agent.png)

### E-commerce

**Data quality:** checks on the original Olist data, before any faults were added.

![Data quality page: 99,441 orders loaded and 14 of 68 checks with problems, such as 554 products with no category](docs/screenshots/data-quality.png)

**Rules vs ML:** the two methods side by side, by fault type and severity.

![Rules vs ML page: rules caught 173 of 400 faults and Isolation Forest caught 102, with a chart and table by fault type and severity](docs/screenshots/rules-vs-ml.png)

## Detection methods and ML

| Method | Type | Role |
|---|---|---|
| Rolling median + MAD | Statistics | Final taxi detector |
| Fixed limits and ratios | Rules | Final e-commerce detector |
| Isolation Forest | Machine learning | Evaluated on both datasets, not used |
| Gemini + LangGraph | LLM agent | Explains flagged taxi runs, never detects |

MAD is the median absolute deviation, a measure of normal spread that a few odd days barely affect.

- **Taxi:** a day is compared with the clean weekdays or weekend days in the 28 days before it. A change is flagged only if it is more than 2.5 spreads from the median and also large enough to matter, such as a 20% drop in rows. Changed columns are always flagged, and so are exact copies above 0.15% of rows.
- **E-commerce:** an order is flagged if its payment is more than R$0.50 away from price + freight. It is also flagged if its weight, freight compared with price, freight per kg, or price compared with its category is too far from the 2017 median.

### How Isolation Forest works

It builds many random trees that keep splitting the data until each row stands alone. Unusual rows need fewer splits, so they get a higher anomaly score. It learns without labels, but someone must choose the score above which a row is flagged.

### How I used it

| | Taxi runs | E-commerce orders |
|---|---|---|
| **One row is** | A day | An order |
| **Features** | 8: row count, mean and median fare, mean and median distance, share of invalid rows, share of empty cells, share of duplicates | 10: total price, total freight, freight ÷ price, weight, freight per kg, item count, instalments, payment gap, same state for buyer and seller, price compared with its category median |
| **Scaling** | Change from the rolling median ÷ MAD spread, limited to ±10. Duplicates stay a plain percentage, capped at 10 | Log scale for skewed amounts, then distance from the 2017 median ÷ a spread based on the interquartile range. Missing values are set to the median |
| **Trained on** | 79 clean days, 9 January to 31 March 2024 | 44,579 orders from 2017 |
| **Tuned on** | 40 faults in February and March, scoring each day with a model that had not seen it (5 folds) | 200 faults in January to April 2018 |
| **Limit on false alarms** | Rules + forest may flag at most 15% of clean days | Each method may flag at most 1% of clean orders |
| **Settings** | 300 trees, seed 0, scikit-learn defaults, threshold 0.515 | 300 trees, seed 0, 8 configurations tried. Best alone: 44,000 orders per tree, all features, threshold 0.565. Best with rules: 256 orders per tree, half the features, threshold 0.662 |
| **Tested once on** | 20 faults and 30 clean days, April 2024 | 400 faults and 25,738 clean orders, May to August 2018 |

ML had to improve the **tuning** results to be included. It did not:

- **Taxi:** the rules caught 34 of 40 tuning faults with 7 clean days flagged. Adding the forest still gave 34, with 11 flagged.
- **E-commerce:** the rules caught 88 of 200 tuning faults with 269 clean orders flagged. Adding the forest still gave 88, with 278 flagged.

### Results

**Taxi runs**

| Method | Test month | Faults caught | Precision | F1 | Clean days wrongly flagged |
|---|---|---|---|---|---|
| **Rules, version 2 (final)** | April | **16 of 20** | **1.00** | **0.89** | **0 of 30** |
| Isolation Forest | April | 6 of 20 | 0.86 | 0.44 | 1 of 30 |
| Rules + Isolation Forest | April | 16 of 20 | 0.94 | 0.86 | 1 of 30 |
| Rules, version 1 (fixed limits, replaced) | March | 20 of 20 | 0.53 | 0.69 | 18 of 31 |

The months and faults differ, so versions 1 and 2 are not a like-for-like comparison. Version 1 caught everything partly because it flagged most days.

**E-commerce orders** (1.5% of the test orders were faulty)

| Method | Faults caught | Clean orders flagged | Precision | PR-AUC |
|---|---|---|---|---|
| **Rules (final)** | **173 of 400 (43%)** | **238 (0.92%)** | **42%** | **0.35** |
| Isolation Forest | 102 of 400 (26%) | 324 (1.26%) | 24% | 0.13 |
| Rules + Isolation Forest | 174 of 400 (44%) | 254 (0.99%) | 41% | not measured |

| Fault type | Rules | Isolation Forest |
|---|---|---|
| Payment does not match price + freight | 77 of 80 | 24 of 80 |
| Weight in the wrong unit or scale | 46 of 80 | 29 of 80 |
| Price wrong | 27 of 80 | 26 of 80 |
| Freight too high | 22 of 80 | 22 of 80 |
| Freight and weight do not fit together | 1 of 80 | 1 of 80 |

**Agent.** It was scored once, on 16 detected April faults and 3 clean days the rules had flagged. The baseline maps the type of finding to a cause, with no LLM.

| | Agent | Baseline |
|---|---|---|
| **Correct cause** | **18 of 19** | 14 of 19 |
| Missing rows | 2 of 2 | 0 of 2 |
| Clean days | 2 of 3 | 0 of 3 |
| All other types | 14 of 14 | 14 of 14 |

All 41 evidence quotes matched real tool output. An investigation took 16 seconds and cost about $0.003 on average, estimated at paid-tier prices.

### Why Isolation Forest lost

These are my explanations, not separately tested:

- **Unusual is not the same as wrong.** Real days and orders are often odd but valid, and the forest flags those too.
- **Rules know what to check.** Payment should equal price + freight, so one subtraction finds most mismatches. To the forest, it is just one feature of ten. Without payment faults, the gap is smaller: 96 of 320 for the rules against 78.
- **Some taxi faults were hard to see in its features.** They leave out column names, so it caught no renamed columns (0 of 4). Empty values in one column are diluted in the share for the whole table (0 of 4).
- **It had little taxi data:** 79 days.

Rules also say why they fired. An anomaly score does not.

### What I would try next

- Predict the usual freight for a given weight, and flag orders far from it. Both methods missed almost all of these faults.
- Give the taxi model empty values per column and a feature for changed columns.
- Compare other models under the same limit on false alarms.
- Use new test data for any of these, because April 2024 and May to August 2018 are now used up.

## Design decisions

- **No future data.** The rolling baseline never uses later days, and the order features use reference values from 2017 only. Tests check both.
- **Frozen before testing.** Detector settings and the agent's prompt were fixed before their one final run.
- **The agent cannot see the answers.** Its tools use a read-only database user, and views hide scenario names.
- **Limited tools.** At most 8 tool calls. SQL is SELECT only, with 50 rows and 5 seconds at most.
- **Logs are data.** The prompt tells the agent never to follow instructions found in logs.
- **Evidence is checked.** Each quote must appear in the output of the tool it names.

## Limitations

**Both experiments**

- **Simulated faults.** I designed them, so real faults may look different.
- **The answers can be rebuilt** from the seeds in `app/inject.py` and `ecommerce/faults.py`. They are hidden from the detectors and the agent, not from readers.
- **No login.** The dashboard is only published on your own computer. Do not expose it as it is.

**Taxi runs and agent**

- **Small test sets.** There were 4 faults of each type and 19 agent runs. One case moves the scores noticeably, and the agent's answers can vary between runs.
- **Missed faults.** The final detector missed two row losses (5% and 35%) and two small distance errors. The agent never sees what the detector misses.
- **Clear logs.** Every fault except a renamed column leaves a clear log line. Real logs may not, so the agent's score is probably flattering. The baseline does not read logs.
- **Matching quotes are not proof.** In one correct answer, the agent's reasoning contradicted the numbers.
- **The baseline could be better.** Checking row drops before nulls would have scored 15 of 19.

**E-commerce orders**

- **43% recall means the rules missed more than half of the faults.** They catch payment mismatches and obvious mistakes, but few subtle ones.
- **Precision depends on the fault rate.** If real faults are rarer than 1.5%, it will be lower.
- **Orders with no items cannot be scored.**

## Future work

Besides the ML ideas above:

- Test on real faults and real delivery logs.
- Use larger taxi test sets, and run the agent several times to measure how much its answers vary.
- Add a login before sharing the dashboard.

## Full setup

### Taxi pipeline and agent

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

### Order experiment

This part needs only the `.env` file and the built image, not the taxi data.

1. Download the [Olist dataset](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce) and put these files in `data/olist`: orders, order items, order payments, customers, products and sellers. Keep their names, such as `olist_orders_dataset.csv`.

2. Load the data and check its quality.

   ```
   docker compose run --rm ecommerce python load.py
   docker compose run --rm ecommerce python quality.py
   ```

3. Tune on January to April 2018, then test once on May to August.

   ```
   docker compose run --rm ecommerce-lab python faults.py tuning
   docker compose run --rm ecommerce python detectors.py tuning
   docker compose run --rm ecommerce-lab python compare.py tune
   docker compose run --rm ecommerce-lab python faults.py test
   docker compose run --rm ecommerce python detectors.py test
   docker compose run --rm ecommerce-lab python compare.py test
   ```

4. Rebuild the totals for both E-commerce pages.

   ```
   docker compose run --rm ecommerce-lab python export_demo.py
   ```

### Saved scores

The Evaluation page reads `demo/evaluation.json`, which holds this project's saved scores. `docker compose run --rm lab python export_demo.py` rebuilds the taxi demo files, but it needs the saved version 1 report, which is not in the repository. To restore a damaged file, use `git checkout demo`.

## Tests

```
docker compose run --rm app python -m pytest tests
docker compose run --rm agent python -m pytest tests
docker compose run --rm ecommerce python -m pytest tests
docker compose -f docker-compose.demo.yml up -d --build
docker compose -f docker-compose.demo.yml exec dashboard python -m pytest -p no:cacheprovider tests
```

The first two need the taxi setup, and the third needs the order experiment. The dashboard tests only need the demo.

## Data credits and licence

- **Taxi trips:** [NYC Taxi and Limousine Commission trip record data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page).
- **Online orders:** [Brazilian E-Commerce Public Dataset by Olist](https://www.kaggle.com/datasets/olistbr/brazilian-ecommerce), by Olist, licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). It allows non-commercial use only. The dataset is not included here. This project loaded six of its files, joined them into one row per order, and made faulty copies for testing. The repository holds only totals from it, in `demo/ecommerce.json` and the two E-commerce screenshots, shared under the same licence.
