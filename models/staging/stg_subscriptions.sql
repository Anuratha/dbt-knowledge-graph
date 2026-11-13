{{ config(
    materialized = 'table'
)
}}

select * from {{ref('subscriptions')}}