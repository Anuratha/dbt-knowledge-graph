{{config(
    materialized = 'table'
)
}}

select
    m.movie_id,
    m.movie_title,
    m.release_year,
    m.duration_minutes,
    m.original_language,
    m.production_country_code,
    m.maturity_rating,
    m.is_original,
    m.catalog_added_date,
    m.synopsis,

    -- ViewingSession
    vs.session_id,
    vs.user_id,
    vs.subscription_id,
    vs.started_at,
    vs.ended_at,
    vs.watch_seconds,
    vs.completion_percentage,
    vs.is_completed,
    vs.device_type,
    vs.country_code,  

    -- MovieRating
    r.rating_id,    
    r.rating_value,
    r.rated_at,
    r.review_text,

    -- MovieCredit and People
    c.person_id,
    c.credit_role,
    c.character_name,
    c.billing_order,
    c.full_name,
    c.date_of_birth,

    -- MovieGenre and Genre
    g.genre_id,
    g.genre_name
from {{ref('stg_movies')}} m
left join {{ ref('mart_movie_viewing_sessions') }} vs on vs.movie_id = m.movie_id
left join {{ ref('mart_movie_ratings') }}          r  on r.movie_id  = m.movie_id
left join {{ ref('mart_movie_credits') }}          c  on c.movie_id  = m.movie_id
left join {{ ref('mart_movie_genres') }}           g  on g.movie_id  = m.movie_id

