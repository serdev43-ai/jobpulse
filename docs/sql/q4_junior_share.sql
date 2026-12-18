-- Q4: share of junior-friendly vacancies per week and region
select iso_week, region, total_vacancies, junior_friendly_vacancies, junior_share
from analytics.mart_junior_share_weekly
order by iso_week, region;
