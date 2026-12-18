-- Q2. Grain: period x skill_a x skill_b (skill_a_id < skill_b_id).
-- Universe = vacancies with at least one mapped skill. support = P(a and b),
-- confidence_a_to_b = P(b | a), lift = P(a and b) / (P(a) P(b)); lift > 1 = appear together more
-- than chance. Pairs seen fewer than var('cooccurrence_min_pairs') times are dropped.
with vs as (
    select f.vacancy_id, f.published_at, s.skill_id
    from {{ ref('fct_vacancy') }} f
    join {{ ref('int_vacancy_skills') }} s on s.vacancy_id = f.vacancy_id
),

bounds as (select max(published_at) as max_published from {{ ref('fct_vacancy') }}),

periods as (
    select 'all_time'::text as period, vacancy_id, skill_id from vs
    union all
    select 'last_28d', vs.vacancy_id, vs.skill_id from vs, bounds
    where vs.published_at > bounds.max_published - interval '28 days'
),

n_total as (select period, count(distinct vacancy_id) as n from periods group by 1),
n_skill as (select period, skill_id, count(*) as n from periods group by 1, 2),

pairs as (
    select a.period, a.skill_id as skill_a_id, b.skill_id as skill_b_id, count(*) as n_both
    from periods a
    join periods b on b.period = a.period and b.vacancy_id = a.vacancy_id and a.skill_id < b.skill_id
    group by 1, 2, 3
)

select
    p.period::text as period,
    p.skill_a_id::text as skill_a_id,
    p.skill_b_id::text as skill_b_id,
    p.n_both::integer as n_both,
    na.n::integer as n_a,
    nb.n::integer as n_b,
    t.n::integer as n_total,
    round(p.n_both::numeric / t.n, 4)::numeric as support,
    round(p.n_both::numeric / na.n, 4)::numeric as confidence_a_to_b,
    round(p.n_both::numeric / nb.n, 4)::numeric as confidence_b_to_a,
    round(p.n_both::numeric * t.n / (na.n * nb.n), 3)::numeric as lift
from pairs p
join n_total t on t.period = p.period
join n_skill na on na.period = p.period and na.skill_id = p.skill_a_id
join n_skill nb on nb.period = p.period and nb.skill_id = p.skill_b_id
where p.n_both >= {{ var('cooccurrence_min_pairs') }}
