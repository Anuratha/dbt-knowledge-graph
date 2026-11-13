{{ config(
    materialized = 'table'
)
}}

select * from {{ref('viewing_sessions')}}