# Findings (snapshot)

**Read this first.** This is one collection run on **2026-12-18**: 102 canonical vacancies (UA 75, EU-remote 27), published 2026-11-19 … 2026-12-18. Fields were extracted by the **keyword rules baseline** (`rules-baseline | rules_v1`), not an LLM; its accuracy on the hand-labelled set is **TBD** (labels pending). Weekly trends need several weeks of collection, so every "change" figure is NULL for now (the marts require ≥ 20 vacancies in both 4-week windows). Queries: `docs/sql/`.

## Q1. Most requested skills (share of vacancies, last 4 weeks, all regions)
Python 81%, SQL 74%, ETL/ELT 57%, CI/CD 50%, Data quality 46%, Git 46%, Data modeling 44%, Azure 41%, AWS 36%, Spark 35%, Airflow 32%, Data lake 31%, LLM 31%, Databricks 30%, Data warehousing 30%.
Trend (growth vs prior 4 weeks): **TBD** — not enough history.

## Q2. Skills that go together (lift, ≥ 5 joint postings)
Java + Scala (lift 12.1), Grafana + Prometheus (11.3), Apache Hudi + Iceberg (9.3), LangChain + OpenAI API (8.7), PyTorch + scikit-learn (8.5), Dagster + Prefect (8.1), Azure Data Factory + Azure Databricks (6.8). With ~100 vacancies these are indicative only.

## Q3. Salaries
Only 9 canonical vacancies carry a salary (listing or text): median USD 4,000/month (p25 950, p75 7,479), Python subset n = 7. Per-seniority and per-skill cells are below the n ≥ 5 threshold and are suppressed. **Not enough data for conclusions.**

## Q4. Junior-friendly share
2.2% overall (UA 1.5%, EU-remote 4.2%). Seniority was identified for 73 / 102 vacancies.

## Q5. AI skills (LLM, RAG, vector DBs, LangChain, MCP …)
47% of vacancies ask for at least one (UA 45%, EU-remote 52%). The source mix leans to AI/ML categories (DOU "AI/ML" feed, Himalayas "machine learning" query), so this overstates the share among pure data-engineering roles. Trend over time: **TBD**.
