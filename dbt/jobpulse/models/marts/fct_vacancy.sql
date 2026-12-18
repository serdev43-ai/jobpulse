-- Grain: one canonical, non-archived vacancy (cross-source duplicates collapsed) with its
-- current extraction. A plain table, not incremental: at thousands of rows a full rebuild takes
-- milliseconds, and switching the current prompt/model var must rewrite every row anyway.
with v as (
    select * from {{ ref('stg_vacancies') }}
    where is_canonical and not is_archived
),

e as (
    select * from {{ ref('int_extraction_current') }}
),

skills as (
    select s.vacancy_id, count(*) as n_skills, bool_or(d.is_ai_skill) as has_ai_skill
    from {{ ref('int_vacancy_skills') }} s
    join {{ ref('dim_skill') }} d on d.skill_id = s.skill_id
    group by s.vacancy_id
),

salary as (
    -- Salary precedence: structured listing fields from the source, then the extraction.
    select
        v.vacancy_id,
        case
            when (v.source_salary_min is not null or v.source_salary_max is not null)
                 and v.source_salary_currency is not null then 'listing'
            when e.salary_min is not null or e.salary_max is not null then 'extraction'
        end as salary_source
    from v left join e on e.vacancy_id = v.vacancy_id
),

joined as (
    select
        v.*,
        e.vacancy_id is not null as has_extraction,
        e.seniority, e.english_level, e.remote_policy, e.domain, e.years_experience_min,
        e.prompt_version, e.model_id,
        s.salary_source,
        case s.salary_source when 'listing' then v.source_salary_min when 'extraction' then e.salary_min end as salary_min_orig,
        case s.salary_source when 'listing' then v.source_salary_max when 'extraction' then e.salary_max end as salary_max_orig,
        case s.salary_source when 'listing' then v.source_salary_currency when 'extraction' then e.salary_currency end as salary_currency_orig,
        case s.salary_source when 'listing' then coalesce(v.source_salary_period, 'month') when 'extraction' then e.salary_period end as salary_period_orig,
        coalesce(k.n_skills, 0) as n_skills,
        coalesce(k.has_ai_skill, false) as has_ai_skill
    from v
    left join e on e.vacancy_id = v.vacancy_id
    left join salary s on s.vacancy_id = v.vacancy_id
    left join skills k on k.vacancy_id = v.vacancy_id
)

select
    j.vacancy_id::text as vacancy_id,
    j.source::text as source,
    j.source_url::text as source_url,
    j.title::text as title,
    j.company::text as company,
    j.region::text as region,
    j.lang::text as lang,
    j.published_at::timestamptz as published_at,
    j.iso_week::date as iso_week,
    j.published_month::date as published_month,
    j.has_extraction::boolean as has_extraction,
    coalesce(j.seniority, 'unknown')::text as seniority,
    coalesce(j.english_level, 'unknown')::text as english_level,
    coalesce(j.remote_policy, 'unknown')::text as remote_policy,
    coalesce(j.domain, 'unknown')::text as domain,
    j.years_experience_min::integer as years_experience_min,
    j.salary_source::text as salary_source,
    j.salary_min_orig::numeric as salary_min_orig,
    j.salary_max_orig::numeric as salary_max_orig,
    j.salary_currency_orig::text as salary_currency_orig,
    j.salary_period_orig::text as salary_period_orig,
    {{ to_usd_month('j.salary_min_orig', 'j.salary_period_orig') }}::numeric as salary_min_usd_month,
    {{ to_usd_month('j.salary_max_orig', 'j.salary_period_orig') }}::numeric as salary_max_usd_month,
    j.n_skills::integer as n_skills,
    j.has_ai_skill::boolean as has_ai_skill,
    (
        coalesce(j.seniority, 'unknown') in ('intern', 'junior')
        or (coalesce(j.seniority, 'unknown') = 'unknown' and j.years_experience_min <= 1)
    )::boolean as is_junior_friendly,
    j.prompt_version::text as prompt_version,
    j.model_id::text as model_id
from joined j
-- FX for the posting month; months outside the seed use the nearest month available.
left join lateral (
    select uah_per_unit from {{ ref('fx_rates_monthly') }} r
    where r.currency = j.salary_currency_orig
    order by (r.month > j.published_month), abs(r.month - j.published_month)
    limit 1
) fx on true
left join lateral (
    select uah_per_unit from {{ ref('fx_rates_monthly') }} r
    where r.currency = 'USD'
    order by (r.month > j.published_month), abs(r.month - j.published_month)
    limit 1
) fx_usd on true
