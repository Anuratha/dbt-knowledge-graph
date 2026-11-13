{{config(
    materialized = 'table'
)
}}

select
    -- MovieGenre
    mg.movie_id,
    mg.genre_id,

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

    -- Genre
    g.genre_name
from {{ ref('stg_movie_genres') }} mg
left join {{ ref('stg_movies') }} m
    on m.movie_id = mg.movie_id
left join {{ ref('stg_genres') }} g
    on g.genre_id = mg.genre_id
