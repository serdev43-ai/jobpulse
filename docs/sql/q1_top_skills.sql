-- Q1: top skills in the latest 4 weeks per region, with change vs the 4 weeks before
select region, d.canonical_name as skill, n_last_4w, share_last_4w, share_prior_4w, share_change_pp
from analytics.mart_skill_demand_weekly m
join analytics.dim_skill d using (skill_id)
where iso_week = (select max(iso_week) from analytics.mart_skill_demand_weekly)
  and region = 'ALL'
order by n_last_4w desc, skill
limit 15;
