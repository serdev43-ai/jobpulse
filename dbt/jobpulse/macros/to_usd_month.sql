{#-
  Convert an amount to USD per month.
  period: year → /12, hour → *168 (≈ 40 h × 4.2 weeks), month → as is.
  FX: NBU official rate on the first day of the posting month (seed fx_rates_monthly);
  amount_usd = amount * uah_per_unit(currency) / uah_per_unit(USD).
  Expects joins aliased fx (currency) and fx_usd (USD) for the same month.
-#}
{% macro to_usd_month(amount, period) -%}
    round(
        ({{ amount }})::numeric
        * case {{ period }} when 'year' then 1.0 / 12 when 'hour' then 168 else 1 end
        * fx.uah_per_unit / fx_usd.uah_per_unit
    , 0)
{%- endmacro %}
