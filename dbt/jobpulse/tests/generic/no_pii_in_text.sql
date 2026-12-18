{#- Fails for rows whose text still contains an email address or an international phone number. -#}
{% test no_pii_in_text(model, column_name) %}
select {{ column_name }}
from {{ model }}
where {{ column_name }} ~* '[a-z0-9._%+-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}'
   or {{ column_name }} ~ '\+[0-9][0-9 ().-]{8,}[0-9]'
{% endtest %}
