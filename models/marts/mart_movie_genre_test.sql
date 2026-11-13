{{ config(materialized='table') }}

SELECT
    m.movie_id,
    m.movie_title,
    g.genre_name,

    -- Transformation using columns from two models
    m.movie_title || ' - ' || g.genre_name AS movie_genre_label

FROM {{ ref('stg_movies') }} m

LEFT JOIN {{ ref('mart_movie_genres') }} g
    ON m.movie_id = g.movie_id