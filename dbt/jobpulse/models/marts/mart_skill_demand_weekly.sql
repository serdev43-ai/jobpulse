-- Q1. Grain: iso_week x region (UA, EU_REMOTE, ALL) x skill.
-- Growth compares SHARES (skill vacancies / all vacancies) of the last 4 weeks with the 4 weeks
-- before, so adding a new source (more vacancies overall) does not look like skill growth.
-- share_change_pp is NULL unless both windows hold >= var('trend_min_total') vacancies:
-- a share computed over a handful of postings is noise, not a trend.
with base as (
    select f.vacancy_id, f.iso_week, f.region from {{ ref('fct_vacancy') }} f
    union all
    select f.vacancy_id, f.iso_week, 'ALL' from {{ ref('fct_vacancy') }} f
),

totals as (
    select
        iso_week, region,
        count(*) as total_vacancies
    from base group by 1, 2
),

totals_w as (
    select
        iso_week, region, total_vacancies,
        sum(total_vacancies) over (partition by region order by iso_week
            range between interval '21 days' preceding and current row) as total_last_4w,
        sum(total_vacancies) over (partition by region order by iso_week
            range between interval '49 days' preceding and interval '28 days' preceding) as total_prior_4w
    from totals
),

counts as (
    select b.iso_week, b.region, s.skill_id, count(distinct b.vacancy_id) as n_vacancies
    from base b
    join {{ ref('int_vacancy_skills') }} s on s.vacancy_id = b.vacancy_id
    group by 1, 2, 3
),

counts_w as (
    select
        c.*,
        sum(n_vacancies) over w_last as n_last_4w,
        coalesce(sum(n_vacancies) over w_prior, 0) as n_prior_4w
    from counts c
    window
        w_last as (partition by region, skill_id order by iso_week
            range between interval '21 days' preceding and current row),
        w_prior as (partition by region, skill_id order by iso_week
            range between interval '49 days' preceding and interval '28 days' preceding)
)

select
    c.iso_week::date as iso_week,
    c.region::text as region,
    c.skill_id::text as skill_id,
    c.n_vacancies::integer as n_vacancies,
    t.total_vacancies::integer as total_vacancies,
    round(c.n_vacancies::numeric / t.total_vacancies, 4)::numeric as share,
    c.n_last_4w::integer as n_last_4w,
    c.n_prior_4w::integer as n_prior_4w,
    t.total_last_4w::integer as total_last_4w,
    t.total_prior_4w::integer as total_prior_4w,
    round(c.n_last_4w::numeric / nullif(t.total_last_4w, 0), 4)::numeric as share_last_4w,
    round(c.n_prior_4w::numeric / nullif(t.total_prior_4w, 0), 4)::numeric as share_prior_4w,
    case when t.total_last_4w >= {{ var('trend_min_total') }}
              and t.total_prior_4w >= {{ var('trend_min_total') }} then round(
        (c.n_last_4w::numeric / nullif(t.total_last_4w, 0)
         - c.n_prior_4w::numeric / nullif(t.total_prior_4w, 0)) * 100, 2
    ) end::numeric as share_change_pp
from counts_w c
join totals_w t on t.iso_week = c.iso_week and t.region = c.region
