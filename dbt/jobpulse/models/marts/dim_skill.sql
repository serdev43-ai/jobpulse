-- Canonical skills from the taxonomy seed. Grain: skill.
select
    skill_id::text as skill_id,
    canonical_name::text as canonical_name,
    category::text as category,
    is_ai_skill::boolean as is_ai_skill
from {{ ref('skill_taxonomy') }}
