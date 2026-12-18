-- Bridge: grain = vacancy x canonical skill (only skills mapped to the taxonomy).
select distinct s.vacancy_id, s.skill_id
from {{ ref('stg_extraction_skills') }} s
join {{ ref('int_extraction_current') }} c
  on c.vacancy_id = s.vacancy_id
 and c.content_hash = s.content_hash
 and c.prompt_version = s.prompt_version
 and c.model_id = s.model_id
where s.skill_id is not null
