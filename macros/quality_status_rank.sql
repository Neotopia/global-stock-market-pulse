{#- Precedence of data_quality statuses when several rules hit the same
    (ticker, field): the lowest rank wins. A hand check beats everything, then
    the signals that say "do not trust this value", then the softer ones. -#}
{% macro quality_status_rank(status) -%}
    case {{ status }}
        when 'verified'  then 1
        when 'divergent' then 2
        when 'missing'   then 3
        when 'stale'     then 4
        when 'estimated' then 5
        when 'reported'  then 6
    end
{%- endmacro %}
