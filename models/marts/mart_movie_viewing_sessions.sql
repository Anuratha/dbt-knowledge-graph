{{config(
    materialized = 'table'
)
}}


select
    -- ViewingSession
    vs.session_id,
    vs.user_id,
    vs.subscription_id,
    vs.movie_id,
    vs.started_at, 
    vs.ended_at,
    vs.watch_seconds,
    vs.completion_percentage,
    vs.is_completed,
    vs.device_type,
    vs.country_code,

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
from {{ ref('stg_viewing_sessions') }} vs
left join {{ ref('stg_movies') }} m
    on m.movie_id = vs.movie_id
