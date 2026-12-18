-- The "current" extraction of each vacancy's CURRENT text: prompt_version + model_id from vars.
-- Fallback (documented): a vacancy without a current-version extraction has no row here, and
-- fct_vacancy keeps it with has_extraction = false rather than mixing in another version.
select e.*
from {{ ref('stg_extractions') }} e
join {{ ref('stg_vacancies') }} v
  on v.vacancy_id = e.vacancy_id
 and v.content_hash = e.content_hash
where e.prompt_version = '{{ var("current_prompt_version") }}'
  and e.model_id = '{{ var("current_model_id") }}'
