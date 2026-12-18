-- Grain: prompt_version x model_id. Validation-failure rate, unmapped-skill rate, tokens,
-- latency, cost estimate and cache-hit rate — the numbers behind ADR 0004 and docs/cost.md.
with att as (
    select
        prompt_version, model_id,
        count(*) as n_extractions,
        count(*) filter (where status = 'ok') as n_ok,
        count(*) filter (where status = 'invalid') as n_invalid,
        count(*) filter (where status = 'failed') as n_failed
    from {{ ref('stg_extraction_attempts') }}
    group by 1, 2
),

sk as (
    select prompt_version, model_id, count(*) as n_skills, count(*) filter (where skill_id is null) as n_unmapped
    from {{ ref('stg_extraction_skills') }}
    group by 1, 2
),

calls as (
    select
        prompt_version, model_id,
        count(*) filter (where not cache_hit) as n_provider_calls,
        count(*) filter (where cache_hit) as n_cache_hits,
        avg(input_tokens) filter (where not cache_hit) as avg_input_tokens,
        avg(output_tokens) filter (where not cache_hit) as avg_output_tokens,
        avg(latency_ms) filter (where not cache_hit) as avg_latency_ms,
        sum(est_cost_usd) as est_cost_usd
    from {{ ref('stg_llm_calls') }}
    where purpose = 'extract'
    group by 1, 2
)

select
    a.prompt_version::text as prompt_version,
    a.model_id::text as model_id,
    a.n_extractions::integer as n_extractions,
    a.n_ok::integer as n_ok,
    a.n_invalid::integer as n_invalid,
    a.n_failed::integer as n_failed,
    round(a.n_invalid::numeric / nullif(a.n_extractions, 0), 4)::numeric as validation_failure_rate,
    round(coalesce(sk.n_unmapped, 0)::numeric / nullif(sk.n_skills, 0), 4)::numeric as unmapped_skill_rate,
    coalesce(c.n_provider_calls, 0)::integer as n_provider_calls,
    coalesce(c.n_cache_hits, 0)::integer as n_cache_hits,
    round(c.n_cache_hits::numeric / nullif(c.n_cache_hits + c.n_provider_calls, 0), 4)::numeric as cache_hit_rate,
    round(c.avg_input_tokens, 1)::numeric as avg_input_tokens,
    round(c.avg_output_tokens, 1)::numeric as avg_output_tokens,
    round(c.avg_latency_ms, 1)::numeric as avg_latency_ms,
    c.est_cost_usd::numeric as est_cost_usd
from att a
left join sk on sk.prompt_version = a.prompt_version and sk.model_id = a.model_id
left join calls c on c.prompt_version = a.prompt_version and c.model_id = a.model_id
