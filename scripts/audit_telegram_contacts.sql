\set QUIET on
\pset pager off
\timing off

\echo 'Scope: verified Instagram accounts'
SELECT count(*) AS verified_instagram_accounts
FROM accounts
WHERE platform = 'INSTAGRAM' AND status = 'verified';

\echo 'Shortlisted verified Instagram accounts'
SELECT count(DISTINCT s.account_id) AS shortlisted_accounts
FROM user_shortlists AS s
JOIN accounts AS a ON a.id = s.account_id
WHERE s.is_shortlisted
  AND a.platform = 'INSTAGRAM'
  AND a.status = 'verified';

\echo 'Non-empty Telegram fields (accounts and stored values)'
WITH verified AS (
    SELECT a.id, a.raw_metadata->'contacts' AS contacts
    FROM accounts AS a
    WHERE a.platform = 'INSTAGRAM' AND a.status = 'verified'
), fields(field) AS (
    VALUES
        ('telegram_handles'),
        ('telegram_personal'),
        ('advertising_telegrams'),
        ('telegram_channels')
), expanded AS (
    SELECT v.id, f.field, e.value
    FROM verified AS v
    CROSS JOIN fields AS f
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->f.field) = 'array'
             THEN v.contacts->f.field
             ELSE '[]'::jsonb
        END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
)
SELECT f.field,
       count(DISTINCT v.id) FILTER (WHERE e.value IS NOT NULL) AS accounts_with_values,
       count(e.value) AS stored_values,
       count(DISTINCT lower(btrim(e.value))) AS distinct_values_case_insensitive
FROM verified AS v
CROSS JOIN fields AS f
LEFT JOIN expanded AS e ON e.id = v.id AND e.field = f.field
GROUP BY f.field
ORDER BY f.field;

\echo 'Coverage by at least one stored Telegram candidate'
WITH verified AS (
    SELECT a.id, a.raw_metadata->'contacts' AS contacts
    FROM accounts AS a
    WHERE a.platform = 'INSTAGRAM' AND a.status = 'verified'
), candidate AS (
    SELECT v.id, lower(btrim(e.value)) AS value
    FROM verified AS v
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->'telegram_handles') = 'array'
             THEN v.contacts->'telegram_handles' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT v.id, lower(btrim(e.value)) AS value
    FROM verified AS v
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->'telegram_personal') = 'array'
             THEN v.contacts->'telegram_personal' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT v.id, lower(btrim(e.value)) AS value
    FROM verified AS v
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->'advertising_telegrams') = 'array'
             THEN v.contacts->'advertising_telegrams' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT v.id, lower(btrim(e.value)) AS value
    FROM verified AS v
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->'telegram_channels') = 'array'
             THEN v.contacts->'telegram_channels' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
)
SELECT (SELECT count(*) FROM verified) AS total_accounts,
       count(DISTINCT id) AS accounts_with_any_candidate,
       round(100.0 * count(DISTINCT id) / (SELECT count(*) FROM verified), 2) AS coverage_pct,
       count(*) AS distinct_account_candidate_pairs,
       count(DISTINCT value) AS distinct_candidates
FROM candidate;

\echo 'Coverage among shortlisted accounts'
WITH shortlisted AS (
    SELECT DISTINCT a.id, a.raw_metadata->'contacts' AS contacts
    FROM user_shortlists AS s
    JOIN accounts AS a ON a.id = s.account_id
    WHERE s.is_shortlisted
      AND a.platform = 'INSTAGRAM' AND a.status = 'verified'
), candidate AS (
    SELECT s.id
    FROM shortlisted AS s
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(s.contacts->'telegram_handles') = 'array'
             THEN s.contacts->'telegram_handles' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT s.id
    FROM shortlisted AS s
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(s.contacts->'telegram_personal') = 'array'
             THEN s.contacts->'telegram_personal' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT s.id
    FROM shortlisted AS s
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(s.contacts->'advertising_telegrams') = 'array'
             THEN s.contacts->'advertising_telegrams' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
    UNION
    SELECT s.id
    FROM shortlisted AS s
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(s.contacts->'telegram_channels') = 'array'
             THEN s.contacts->'telegram_channels' ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
)
SELECT (SELECT count(*) FROM shortlisted) AS total_shortlisted,
       count(DISTINCT id) AS shortlisted_with_any_candidate,
       round(100.0 * count(DISTINCT id) / NULLIF((SELECT count(*) FROM shortlisted), 0), 2) AS coverage_pct
FROM candidate;

\echo 'Same candidate assigned to conflicting fields (account counts)'
WITH verified AS (
    SELECT a.id, a.raw_metadata->'contacts' AS contacts
    FROM accounts AS a
    WHERE a.platform = 'INSTAGRAM' AND a.status = 'verified'
), tagged AS (
    SELECT v.id, f.field, lower(btrim(e.value)) AS value
    FROM verified AS v
    CROSS JOIN LATERAL (VALUES
        ('telegram_handles'),
        ('telegram_personal'),
        ('advertising_telegrams'),
        ('telegram_channels')
    ) AS f(field)
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->f.field) = 'array'
             THEN v.contacts->f.field ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
), normalized AS (
    SELECT id, field,
           regexp_replace(value, '^(@|https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/)', '') AS value
    FROM tagged
), flags AS (
    SELECT id, value,
           bool_or(field = 'telegram_personal') AS personal,
           bool_or(field = 'advertising_telegrams') AS advertising,
           bool_or(field = 'telegram_channels') AS channel
    FROM normalized
    GROUP BY id, value
)
SELECT count(*) FILTER (WHERE personal AND advertising) AS personal_and_advertising,
       count(*) FILTER (WHERE personal AND channel) AS personal_and_channel,
       count(*) FILTER (WHERE advertising AND channel) AS advertising_and_channel,
       count(*) FILTER (WHERE (personal::int + advertising::int + channel::int) > 1) AS any_role_conflict
FROM flags;

\echo 'Syntactically eligible direct-message candidates (NOT Telethon-verified)'
WITH verified AS (
    SELECT a.id, a.raw_metadata->'contacts' AS contacts
    FROM accounts AS a
    WHERE a.platform = 'INSTAGRAM' AND a.status = 'verified'
), tagged AS (
    SELECT v.id, f.field, lower(btrim(e.value)) AS raw_value
    FROM verified AS v
    CROSS JOIN LATERAL (VALUES
        ('telegram_handles'),
        ('telegram_personal'),
        ('advertising_telegrams'),
        ('telegram_channels')
    ) AS f(field)
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->f.field) = 'array'
             THEN v.contacts->f.field ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
), normalized AS (
    SELECT DISTINCT id, field,
           rtrim(regexp_replace(raw_value,
               '^(@|https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/)', ''),
               '/.,;:!?') AS value
    FROM tagged
), classified AS (
    SELECT id, value,
           bool_or(field = 'telegram_channels') AS is_channel,
           bool_or(field IN ('telegram_handles', 'telegram_personal', 'advertising_telegrams')) AS is_direct_field
    FROM normalized
    GROUP BY id, value
), eligible AS (
    SELECT id, value
    FROM classified
    WHERE is_direct_field
      AND NOT is_channel
      AND value !~ '(^|/)joinchat/'
      AND value NOT LIKE '+%'
      AND value NOT LIKE '%bot'
      AND value ~ '^[a-z0-9_]{5,32}$'
      AND value ~ '[a-z]'
)
SELECT (SELECT count(*) FROM verified) AS total_accounts,
       count(DISTINCT id) AS accounts_with_eligible_candidate,
       round(100.0 * count(DISTINCT id) / (SELECT count(*) FROM verified), 2) AS coverage_pct,
       count(*) AS eligible_account_candidate_pairs
FROM eligible;

\echo 'Shortlisted accounts with syntactically eligible direct-message candidates'
WITH shortlisted AS (
    SELECT DISTINCT a.id, a.raw_metadata->'contacts' AS contacts
    FROM user_shortlists AS s
    JOIN accounts AS a ON a.id = s.account_id
    WHERE s.is_shortlisted
      AND a.platform = 'INSTAGRAM' AND a.status = 'verified'
), tagged AS (
    SELECT v.id, f.field, lower(btrim(e.value)) AS raw_value
    FROM shortlisted AS v
    CROSS JOIN LATERAL (VALUES
        ('telegram_handles'),
        ('telegram_personal'),
        ('advertising_telegrams'),
        ('telegram_channels')
    ) AS f(field)
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE WHEN jsonb_typeof(v.contacts->f.field) = 'array'
             THEN v.contacts->f.field ELSE '[]'::jsonb END
    ) AS e
    WHERE NULLIF(btrim(e.value), '') IS NOT NULL
), normalized AS (
    SELECT DISTINCT id, field,
           rtrim(regexp_replace(raw_value,
               '^(@|https?://(www\.)?(t\.me|telegram\.me|telegram\.dog)/)', ''),
               '/.,;:!?') AS value
    FROM tagged
), classified AS (
    SELECT id, value,
           bool_or(field = 'telegram_channels') AS is_channel,
           bool_or(field IN ('telegram_handles', 'telegram_personal', 'advertising_telegrams')) AS is_direct_field
    FROM normalized
    GROUP BY id, value
), eligible AS (
    SELECT id, value
    FROM classified
    WHERE is_direct_field
      AND NOT is_channel
      AND value !~ '(^|/)joinchat/'
      AND value NOT LIKE '+%'
      AND value NOT LIKE '%bot'
      AND value ~ '^[a-z0-9_]{5,32}$'
      AND value ~ '[a-z]'
)
SELECT (SELECT count(*) FROM shortlisted) AS total_shortlisted,
       count(DISTINCT id) AS shortlisted_with_eligible_candidate,
       round(100.0 * count(DISTINCT id) / NULLIF((SELECT count(*) FROM shortlisted), 0), 2) AS coverage_pct,
       count(*) AS eligible_account_candidate_pairs
FROM eligible;
