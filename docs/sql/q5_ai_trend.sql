-- Q5: share of vacancies asking for at least one AI skill, per week and region
select iso_week, region, total_vacancies, ai_vacancies, ai_share
from analytics.mart_ai_skill_trend
order by iso_week, region;
