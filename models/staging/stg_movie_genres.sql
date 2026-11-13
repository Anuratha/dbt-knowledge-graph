{{ config(
    materialized = 'table'
)
}}

select * from {{ref('movie_genres')}}