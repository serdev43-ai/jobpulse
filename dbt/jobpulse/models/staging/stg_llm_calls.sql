select
    call_id, vacancy_id, purpose, provider, model_id, prompt_version, attempt, status,
    input_tokens, output_tokens, latency_ms, est_cost_usd, cache_hit, trace_id, run_id, created_at
from {{ source('core', 'llm_calls') }}
