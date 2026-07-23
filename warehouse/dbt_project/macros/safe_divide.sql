{#
  DuckDB has no BigQuery-style SAFE_DIVIDE. This macro returns NULL when the
  denominator is 0 or NULL, otherwise numerator / denominator (as a double).
#}
{% macro safe_divide(numerator, denominator) %}
    CASE
        WHEN {{ denominator }} IS NULL OR {{ denominator }} = 0 THEN NULL
        ELSE ({{ numerator }})::DOUBLE / ({{ denominator }})
    END
{% endmacro %}
