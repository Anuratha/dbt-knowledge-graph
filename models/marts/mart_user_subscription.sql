{{config(
    materialized = 'table'
)
}}
select
    -- Subscription
    s.subscription_id,
    s.user_id,
    s.plan_id,
    s.started_at,
    s.ended_at,
    s.status,
    s.auto_renew,

    -- User
    u.first_name,
    u.last_name,
    u.email as "Email_1",
    u.country_code,
    u.preferred_language,
    u.date_of_birth,
    u.signup_at,
    u.marketing_opt_in,

    -- SubscriptionPlan
    p.plan_name,
    p.monthly_price,
    p.currency,
    p.max_concurrent_streams,
    p.video_quality,
    p.has_ads
from {{ ref('stg_subscriptions') }} s
left join {{ ref('stg_users') }} u
    on u.user_id = s.user_id
left join {{ ref('stg_subscription_plans') }} p
    on p.plan_id = s.plan_id
