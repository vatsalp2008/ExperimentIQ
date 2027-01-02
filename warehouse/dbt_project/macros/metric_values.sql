{#
  Every metric in stats_engine/metrics.py, over a group of rows that each hold one
  user's totals. A column is named after its metric and calculated the same way as
  there: a mean over users, a total over a total, or a percentile of all page loads.
#}
{% macro metric_values() %}
    {{ safe_divide('sum(purchases)', 'sum(sessions)') }}           as purchase_rate,
    avg(case when purchases > 0 then 1 else 0 end)                 as conversion_rate,
    avg(revenue)                                                   as revenue,
    {{ safe_divide('sum(clicks)', 'sum(pageviews)') }}             as ctr,
    {{ safe_divide('sum(pageviews)', 'sum(sessions)') }}           as pageviews_per_session,
    {{ safe_divide('sum(session_seconds)', 'sum(sessions)') }}     as session_duration,
    {{ safe_divide('sum(page_errors)', 'sum(checked_pageviews)') }} as error_rate,
    list_aggregate({{ merged_lists('load_times') }}, 'quantile_cont', 0.50) as load_time_p50,
    list_aggregate({{ merged_lists('load_times') }}, 'quantile_cont', 0.95) as load_time_p95
{% endmacro %}


{# Aggregate: the lists of all rows in one list, which is empty if there are none. #}
{% macro merged_lists(column) %}
    coalesce(flatten(list({{ column }}) filter (where {{ column }} is not null)), [])
{% endmacro %}
