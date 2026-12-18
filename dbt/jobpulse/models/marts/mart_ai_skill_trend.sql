-- Q5. Grain: iso_week x region (UA, EU_REMOTE, ALL). AI skill = taxonomy is_ai_skill
-- (LLM, RAG, vector DBs, embeddings, MCP, LangChain, ...). Classic ML is not counted.
with base as (
    select iso_week, region, has_ai_skill from {{ ref('fct_vacancy') }}
    union all
    select iso_week, 'ALL', has_ai_skill from {{ ref('fct_vacancy') }}
)

select
    iso_week::date as iso_week,
    region::text as region,
    count(*)::integer as total_vacancies,
    count(*) filter (where has_ai_skill)::integer as ai_vacancies,
    round(count(*) filter (where has_ai_skill)::numeric / count(*), 4)::numeric as ai_share
from base
group by 1, 2
