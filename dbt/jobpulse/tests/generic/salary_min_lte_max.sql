{% test salary_min_lte_max(model, min_column, max_column) %}
select *
from {{ model }}
where {{ min_column }} is not null and {{ max_column }} is not null
  and {{ min_column }} > {{ max_column }}
{% endtest %}
