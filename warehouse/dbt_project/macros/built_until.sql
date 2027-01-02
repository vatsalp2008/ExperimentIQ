{#
  For incremental models: how far the last build got. Rows stored after this moment are
  new. A table that is still empty has seen nothing yet.
#}
{% macro built_until() %}
    (select coalesce(max(loaded_at), '-infinity'::timestamp) from {{ this }})
{% endmacro %}
