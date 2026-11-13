{{config(
    materialized = 'table'
)
}}

select
    -- MovieRating
    r.rating_id,
    r.user_id,
    r.movie_id,
    r.rating_value,
    r.rated_at,
    r.review_text,

    -- Movies
    m.movie_title,
    m.release_year,
    m.duration_minutes,
    m.original_language,
    m.production_country_code,
    m.maturity_rating,
    m.is_original,
    m.catalog_added_date,
    m.synopsis
from {{ ref('stg_movie_ratings') }} r
left join {{ ref('stg_movies') }} m
    on m.movie_id = r.movie_id
