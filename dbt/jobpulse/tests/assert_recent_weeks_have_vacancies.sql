-- Every ISO week in the last 8 weeks (up to the latest data) should have >= 1 vacancy.
-- Warn only: new deployments and source outages legitimately produce gaps.
{{ config(severity='warn') }}
with bounds as (
    select max(iso_week) as last_week from {{ ref('stg_vacancies') }}
),
weeks as (
    select generate_series(last_week - interval '7 weeks', last_week, interval '1 week')::date as iso_week
    from bounds
)
select w.iso_week
from weeks w
left join {{ ref('stg_vacancies') }} v on v.iso_week = w.iso_week
group by w.iso_week
having count(v.vacancy_id) = 0
