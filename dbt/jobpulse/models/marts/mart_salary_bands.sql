-- Q3. Grain: seniority (incl. 'all') x skill_id (incl. '__all__'), USD per month.
-- Statistic: salary midpoint per vacancy ((min+max)/2, or the single bound given).
-- Cells with n < var('salary_min_n') are suppressed: small cells are noisy and can identify
-- a single employer's offer.
with sal as (
    select
        vacancy_id, seniority,
        (coalesce(salary_min_usd_month, salary_max_usd_month)
         + coalesce(salary_max_usd_month, salary_min_usd_month)) / 2.0 as mid
    from {{ ref('fct_vacancy') }}
    where coalesce(salary_min_usd_month, salary_max_usd_month) is not null
),

cells as (
    select seniority, '__all__'::text as skill_id, mid from sal
    union all
    select 'all', '__all__', mid from sal
    union all
    select s.seniority, k.skill_id, s.mid
    from sal s join {{ ref('int_vacancy_skills') }} k on k.vacancy_id = s.vacancy_id
    union all
    select 'all', k.skill_id, s.mid
    from sal s join {{ ref('int_vacancy_skills') }} k on k.vacancy_id = s.vacancy_id
)

select
    seniority::text as seniority,
    skill_id::text as skill_id,
    'USD'::text as currency_normalized,
    count(*)::integer as n,
    round(percentile_cont(0.25) within group (order by mid)::numeric, 0)::numeric as p25,
    round(percentile_cont(0.50) within group (order by mid)::numeric, 0)::numeric as median,
    round(percentile_cont(0.75) within group (order by mid)::numeric, 0)::numeric as p75
from cells
group by seniority, skill_id
having count(*) >= {{ var('salary_min_n') }}
