-- Выполняется от postgres после обновления equip_candidates:
-- sudo -u postgres psql -p 5433 -d leadscanner -f /var/py/bizn/pilot/sync_candidate_pool.sql
WITH scored AS (
    SELECT
        e.*,
        round((100 * (
            percent_rank() OVER (ORDER BY profit_mln NULLS FIRST) * 0.40 +
            percent_rank() OVER (ORDER BY rev_mln NULLS FIRST) * 0.30 +
            percent_rank() OVER (ORDER BY margin_pct NULLS FIRST) * 0.20 +
            percent_rank() OVER (ORDER BY employees NULLS FIRST) * 0.10
        ))::numeric, 2) AS value_score
    FROM equip_candidates e
), source AS (
    SELECT DISTINCT ON (s.inn)
        s.inn,
        coalesce(nullif(s.name_short, ''), s.company_name) AS company_name,
        s.okved_main AS industry,
        s.okved_main_name AS activity,
        s.region,
        s.rev_mln,
        s.profit_mln,
        s.margin_pct,
        s.employees,
        s.category,
        s.value_score,
        c.id AS company_id
    FROM scored s
    LEFT JOIN companies c ON c.inn = s.inn
    WHERE s.inn IS NOT NULL AND coalesce(nullif(s.name_short, ''), s.company_name) IS NOT NULL
    ORDER BY s.inn, s.main_hit DESC, s.add_hit DESC
)
INSERT INTO company_candidates (
    inn, company_name, industry, activity, region, revenue_mln, profit_mln,
    margin_pct, employees, category, company_value_score, company_id
)
SELECT inn, company_name, industry, activity, region, rev_mln, profit_mln,
       margin_pct, employees, category, value_score, company_id
FROM source
ON CONFLICT (inn) DO UPDATE SET
    company_name = EXCLUDED.company_name,
    industry = EXCLUDED.industry,
    activity = EXCLUDED.activity,
    region = EXCLUDED.region,
    revenue_mln = EXCLUDED.revenue_mln,
    profit_mln = EXCLUDED.profit_mln,
    margin_pct = EXCLUDED.margin_pct,
    employees = EXCLUDED.employees,
    category = EXCLUDED.category,
    company_value_score = EXCLUDED.company_value_score,
    company_id = coalesce(EXCLUDED.company_id, company_candidates.company_id),
    updated_at = now();
