select vacancy_id, content_hash, prompt_version, model_id, raw_skill, skill_id, match_method, match_score
from {{ source('core', 'extraction_skills') }}
