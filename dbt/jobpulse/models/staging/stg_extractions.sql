-- Successful extractions with the JSON payload parsed into typed columns.
select
    vacancy_id,
    content_hash,
    prompt_version,
    model_id,
    provider,
    attempts,
    extracted_at,
    payload ->> 'seniority' as seniority,
    payload ->> 'english_level' as english_level,
    payload ->> 'remote_policy' as remote_policy,
    payload ->> 'domain' as domain,
    nullif(payload ->> 'salary_min', '')::numeric as salary_min,
    nullif(payload ->> 'salary_max', '')::numeric as salary_max,
    payload ->> 'salary_currency' as salary_currency,
    payload ->> 'salary_period' as salary_period,
    nullif(payload ->> 'years_experience_min', '')::int as years_experience_min,
    jsonb_array_length(coalesce(payload -> 'skills', '[]'::jsonb)) as n_skills_raw
from {{ source('core', 'extractions') }}
where status = 'ok'
