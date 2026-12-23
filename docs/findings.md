# Findings (snapshot)

**Read this first.** Snapshot of **2026-12-23**: 147 canonical vacancies (Ukraine 87, EU-remote
60), published 2026-11-19 … 2026-12-23, from DOU, Djinni, Himalayas and Arbeitnow (Remote OK is
read too, but none of its current postings passed the role filter). Collection started on
2026-12-18 and the feeds list only recent postings, so the ISO week starting 2026-12-14 holds 82
of the 147 vacancies and earlier weeks have 1–23. Fields come from the **keyword rules**
(`rules-baseline | rules_v1`), which beat a local 7B LLM on most fields (docs/evaluation.md): on 50
assistant-labelled vacancies seniority 96%, remote policy 82%, skills F1 83%, salary 80%.
Period-over-period "change" figures are NULL: the marts require ≥ 20 vacancies in both 4-week
windows, and the earlier window has 8. Queries: `docs/sql/`.

## Q1. Most requested skills (share of vacancies, 4 ISO weeks from 2026-11-30, all regions, n = 139)
Python 78%, SQL 68%, ETL/ELT 54%, CI/CD 46%, Data quality 40%, LLM 37%, Data modeling 36%, Git 36%,
AWS 35%, Azure 34%, Apache Spark 32%, Apache Airflow 29%, Data warehousing 27%, dbt 24%,
Snowflake 24%. Trend vs the prior 4 weeks: not reported, too little history.

## Q2. Skills that go together (lift, ≥ 5 joint postings, all time)
Java + Scala (lift 15.2), Grafana + Prometheus (13.3), Dagster + Apache Hudi (12.2), Computer
vision + Fine-tuning (11.6), Apache Hudi + Apache Iceberg (11.2), LangChain + OpenAI API (11.0).
With under 150 vacancies these are indicative only.

## Q3. Salaries
16 canonical vacancies carry a salary (listing or text): median **USD 4,300/month** (p25 1,513,
p75 7,161). Senior is the first seniority with enough data (n = 5, median 4,654). Skills with
n ≥ 5 include Python (13, 3,327), SQL (8, 4,300), Data quality (8, 6,144), ETL/ELT (8, 4,627),
Machine learning (7, 4,000). **Not enough data for conclusions.**

## Q4. Junior-friendly share
3.4% overall, 5 of 147 vacancies (Ukraine 2 of 87, EU-remote 3 of 60) are intern/junior or say no
commercial experience is needed.

## Q5. AI skills (LLM, RAG, vector DBs, agents, MCP …)
48% of vacancies (71 of 147) ask for at least one (Ukraine 46%, EU-remote 52%). Most named: LLM 51,
AI agents 33, RAG 23, AI coding tools 16, MCP 14 (vacancies, same 4 weeks as Q1). The source mix leans to
AI/ML categories (DOU "AI/ML" feed, Himalayas "machine learning" query), so this overstates the
share among pure data-engineering roles. Weekly share: 46%, 52%, 50%, 52% over the last four weeks
(13, 23, 82 and 21 vacancies): flat, and too few weeks to call it a trend.
