# Findings (snapshot)

**Read this first.** Snapshot of **2026-12-20**: 113 canonical vacancies (Ukraine 77, EU-remote
36), published 2026-11-19 … 2026-12-18, from DOU, Djinni, Himalayas, Arbeitnow and Remote OK.
The first collection run was on 2026-12-18 and the feeds list only recent postings, so the last ISO week
(starting 2026-12-14) holds 68 of the 113 vacancies and earlier weeks have 2–23. Fields come
from the **keyword rules baseline** (`rules-baseline | rules_v1`), not an LLM; on 50
assistant-labelled vacancies it scores seniority 96%, remote policy 82%, skills F1 83%,
salary 80% (docs/evaluation.md). Week-over-week "change" figures are NULL: the marts require
≥ 20 vacancies in both 4-week windows, and the earlier window has too few. Queries: `docs/sql/`.

## Q1. Most requested skills (share of vacancies, 4 weeks from 2026-11-23, all regions, n = 111)
Python 78%, SQL 70%, ETL/ELT 58%, CI/CD 48%, Data quality 45%, Data modeling 42%, Git 42%,
Azure 39%, Apache Spark 34%, LLM 33%, AWS 33%, Apache Airflow 32%, Data warehousing 30%,
Data lake 29%, dbt 28%. Trend vs the prior 4 weeks: **TBD**, not enough history.

## Q2. Skills that go together (lift, ≥ 5 joint postings, all time)
Java + Scala (lift 11.8), Grafana + Prometheus (11.3), Dagster + Apache Hudi (11.3),
Computer vision + Fine-tuning (10.1), LangChain + OpenAI API (9.7), Apache Flink + Apache
Iceberg (9.4), Apache Hudi + Iceberg (9.4). With ~100 vacancies these are indicative only.

## Q3. Salaries
11 canonical vacancies carry a salary (listing or text): median **USD 4,000/month**
(p25 915, p75 8,217). Groups with n ≥ 5: Python (n = 9, median 1,700), SQL (6, 4,300),
Data quality (6, 8,217), ETL/ELT (5, 4,600), Machine learning (5, 4,000). Every per-seniority
cell is below n = 5 and is suppressed. **Not enough data for conclusions.**

## Q4. Junior-friendly share
4.1% overall (Ukraine 1.4%, EU-remote 10.7%): 4 of 113 vacancies are intern/junior or say no
commercial experience is needed.

## Q5. AI skills (LLM, RAG, vector DBs, agents, MCP …)
49.6% of vacancies ask for at least one (Ukraine 46.8%, EU-remote 55.6%). Most named: LLM 37,
AI agents 26, RAG 21, MCP 13, AI coding tools 13 (vacancies, last 4 weeks). The source mix
leans to AI/ML categories (DOU "AI/ML" feed, Himalayas "machine learning" query), so this
overstates the share among pure data-engineering roles. Weekly share: 46% → 52% → 53% over
the last three weeks (13, 23 and 68 vacancies); too few weeks to call it a trend.
