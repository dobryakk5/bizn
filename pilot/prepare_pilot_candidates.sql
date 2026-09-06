-- Запуск на hetz:
-- psql -p 5433 -d leadscanner -v cohort=pilot-2026-09 \
--   -v output=/var/py/bizn/pilot/pilot_candidates.csv \
--   -f /var/py/bizn/pilot/prepare_pilot_candidates.sql
--
-- Выгрузка намеренно не ищет сайты: это отдельная проверяемая ручная работа.
-- После поиска заполните url и verification_evidence, затем прогоните
-- check_websites.py на самом hetz и импортируйте ровно 100 подтверждённых строк.

\if :{?cohort}
\else
\set cohort pilot-2026-09
\endif
\if :{?output}
\else
\set output /var/py/bizn/pilot/pilot_candidates.csv
\endif

COPY (
WITH latest_finance AS (
    SELECT max(year) AS year FROM fns_finance
), pool AS (
    SELECT
        e.inn,
        coalesce(nullif(e.name_short, ''), e.company_name) AS company_name,
        e.okved_main AS industry,
        e.okved_main_name AS activity,
        e.region,
        e.rev_mln,
        e.profit_mln,
        e.margin_pct,
        e.employees,
        e.category,
        lf.year AS finance_year
    FROM equip_candidates e
    CROSS JOIN latest_finance lf
    JOIN rmsp r ON r.inn = e.inn
    WHERE e.main_hit
      AND e.employees BETWEEN 10 AND 250
      AND NOT e.is_new
      AND e.date_incl <= current_date - interval '2 years'
      AND NOT EXISTS (SELECT 1 FROM companies c WHERE c.inn = e.inn)
), percentiles AS (
    SELECT *,
        percent_rank() OVER (ORDER BY profit_mln) AS profit_percentile,
        percent_rank() OVER (ORDER BY rev_mln) AS revenue_percentile,
        percent_rank() OVER (ORDER BY margin_pct) AS margin_percentile,
        percent_rank() OVER (ORDER BY employees) AS employee_percentile
    FROM pool
), ranked AS (
    SELECT *, round((100 * (
        profit_percentile * 0.40 + revenue_percentile * 0.30 +
        margin_percentile * 0.20 + employee_percentile * 0.10
    ))::numeric, 2) AS company_value_score
    FROM percentiles
)
SELECT
    :'cohort' AS cohort,
    inn,
    company_name,
    industry,
    activity,
    region,
    finance_year,
    rev_mln,
    profit_mln,
    margin_pct,
    employees,
    round((profit_percentile * 100)::numeric, 2) AS profit_percentile,
    round((revenue_percentile * 100)::numeric, 2) AS revenue_percentile,
    round((margin_percentile * 100)::numeric, 2) AS margin_percentile,
    round((employee_percentile * 100)::numeric, 2) AS employee_percentile,
    company_value_score,
    ''::text AS url,
    ''::text AS verification_evidence
FROM ranked
ORDER BY company_value_score DESC, profit_mln DESC, inn
LIMIT 200
) TO :'output' WITH (FORMAT csv, HEADER true);
