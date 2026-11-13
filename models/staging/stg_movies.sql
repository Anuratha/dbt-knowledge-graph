{{ config(
    materialized = 'table'
)
}}

select * from {{ref('movies')}}