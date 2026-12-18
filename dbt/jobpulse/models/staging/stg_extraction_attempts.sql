-- All extraction rows incl. invalid/failed, for quality marts.
select vacancy_id, content_hash, prompt_version, model_id, provider, status, attempts, error, extracted_at
from {{ source('core', 'extractions') }}
