{{ config(
    materialized = 'table'
)
}}

select * from {{ref('genres')}}