-- Q4. Grain: iso_week x region (UA, EU_REMOTE, ALL).
with base as (
    select iso_week, region, is_junior_friendly, seniority from {{ ref('fct_vacancy') }}
    union all
    select iso_week, 'ALL', is_junior_friendly, seniority from {{ ref('fct_vacancy') }}
)

select
    iso_week::date as iso_week,
    region::text as region,
    count(*)::integer as total_vacancies,
    count(*) filter (where is_junior_friendly)::integer as junior_friendly_vacancies,
    count(*) filter (where seniority <> 'unknown')::integer as seniority_known_vacancies,
    round(count(*) filter (where is_junior_friendly)::numeric / count(*), 4)::numeric as junior_share
from base
group by 1, 2
