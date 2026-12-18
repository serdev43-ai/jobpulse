-- Q3: salary bands (USD/month, midpoint of the posted range), cells with n >= 5 only
select seniority, coalesce(d.canonical_name, 'all skills') as skill, n, p25, median, p75
from analytics.mart_salary_bands s
left join analytics.dim_skill d using (skill_id)
order by (skill_id = '__all__') desc, n desc, seniority
limit 15;
