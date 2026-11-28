{#
  PEA eligibility rule for a stock (Code monétaire et financier, art. L221-31):
  the issuer has its registered office in an EU or EEA state and is subject to
  corporate income tax (or an equivalent tax) at the normal rate.
  country_code is an ISO 3166 alpha-2 code; subject_to_corporate_tax defaults to
  true because a European listed company is taxed unless a regime exempts it
  (French SIIC, Belgian SIR, Spanish SOCIMI...), which the pea_overrides seed handles.
  Returns null when the country is unknown.
#}
{% macro pea_eligible_countries() -%}
    ('AT','BE','BG','HR','CY','CZ','DK','EE','FI','FR','DE','GR','HU','IE','IT','LV',
     'LT','LU','MT','NL','PL','PT','RO','SK','SI','ES','SE','IS','LI','NO')
{%- endmacro %}

{% macro is_pea_eligible(country_code, subject_to_corporate_tax='true') -%}
    case
        when {{ country_code }} is null then null
        else ({{ country_code }} in {{ pea_eligible_countries() }}
              and coalesce({{ subject_to_corporate_tax }}, true))
    end
{%- endmacro %}

{# Composition files name countries in English; map them to ISO alpha-2. #}
{% macro country_name_to_iso2(country_name) -%}
    case {{ country_name }}
        when 'Austria' then 'AT' when 'Belgium' then 'BE' when 'Denmark' then 'DK'
        when 'Finland' then 'FI' when 'France' then 'FR' when 'Germany' then 'DE'
        when 'Greece' then 'GR' when 'Ireland' then 'IE' when 'Italy' then 'IT'
        when 'Luxembourg' then 'LU' when 'Netherlands' then 'NL' when 'Norway' then 'NO'
        when 'Poland' then 'PL' when 'Portugal' then 'PT' when 'Spain' then 'ES'
        when 'Sweden' then 'SE' when 'Switzerland' then 'CH' when 'United Kingdom' then 'GB'
        when 'Czech Republic' then 'CZ' when 'Iceland' then 'IS'
    end
{%- endmacro %}
