{{config(
    materialized = 'table'
)
}}

select
    -- MovieCredit
    c.movie_id,
    c.person_id,
    c.credit_role,
    c.character_name,
    c.billing_order,

    -- Movies
    m.movie_title,
    m.release_year,
    m.duration_minutes,
    m.original_language,
    m.production_country_code,
    m.maturity_rating,
    m.is_original,
    m.catalog_added_date,
    m.synopsis,

    -- People
    pe.full_name,
    pe.date_of_birth,
    pe.country_code
from {{ ref('stg_movie_credits') }} c
left join {{ ref('stg_movies') }} m
    on m.movie_id = c.movie_id
left join {{ ref('stg_people') }} pe
    on pe.person_id = c.person_id
