-- Q2: strongest skill pairs (all time), min 3 co-occurrences, by lift
select a.canonical_name as skill_a, b.canonical_name as skill_b, n_both, confidence_a_to_b, confidence_b_to_a, lift
from analytics.mart_skill_cooccurrence c
join analytics.dim_skill a on a.skill_id = c.skill_a_id
join analytics.dim_skill b on b.skill_id = c.skill_b_id
where period = 'all_time' and n_both >= 5
order by lift desc, n_both desc
limit 12;
