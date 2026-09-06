-- 1. dedup stage -> final rmsp table
DROP TABLE IF EXISTS rmsp;
CREATE TABLE rmsp AS
SELECT DISTINCT ON (inn)
       inn, name_full, name_short, ogrn,
       region_code, region,
       okved_main, okved_main_name,
       CASE WHEN okved_add IS NULL OR okved_add = '' THEN '{}'::text[]
            ELSE string_to_array(okved_add, ',') END AS okved_add,
       category, vid, is_new, employees, date_incl, date_sost
FROM rmsp_stage
ORDER BY inn, date_sost DESC NULLS LAST;
ALTER TABLE rmsp ADD PRIMARY KEY (inn);
CREATE INDEX idx_rmsp_okved_main ON rmsp (okved_main);

-- 2. ОКВЭД whitelist: equipment makers & suppliers
--    25 metal products, 26 electronics, 27 electrical eq., 28 machinery,
--    33 repair/installation of machinery, 46.5 ICT wholesale, 46.6 machinery wholesale
DROP TABLE IF EXISTS equip_candidates;
CREATE TABLE equip_candidates AS
WITH fin AS (
  SELECT inn, company_name, income, expenses,
         income - expenses            AS profit,
         (income - expenses)/income   AS margin
  FROM fns_finance
  WHERE year = 2025 AND income > 0
    AND income BETWEEN 200000000 AND 2000000000
    AND expenses > 0
    AND income - expenses >= 10000000
    AND (income - expenses)/income BETWEEN 0.03 AND 0.5
),
r AS (
  SELECT *,
         (okved_main ~ '^(25|26|27|28|33|46\.5|46\.6)')                       AS main_hit,
         EXISTS (SELECT 1 FROM unnest(okved_add) a
                 WHERE a ~ '^(25|26|27|28|33|46\.5|46\.6)')                    AS add_hit
  FROM rmsp
)
SELECT
  f.inn, r.name_short, f.company_name,
  round(f.income/1e6)  AS rev_mln,
  round(f.profit/1e6)  AS profit_mln,
  round(f.margin*100,1) AS margin_pct,
  r.employees,
  r.category,                       -- 1 micro / 2 small / 3 medium
  r.okved_main, r.okved_main_name,
  r.region, r.date_incl, r.is_new,
  r.main_hit, r.add_hit
FROM fin f
JOIN r ON r.inn = f.inn
WHERE (r.main_hit OR r.add_hit);

-- 3. funnel counts
\echo === funnel ===
SELECT
 (SELECT count(*) FROM fns_finance WHERE year=2025 AND income BETWEEN 200000000 AND 2000000000
    AND expenses>0 AND income-expenses>=10000000 AND (income-expenses)/income BETWEEN 0.03 AND 0.5) AS fin_gate,
 (SELECT count(*) FROM equip_candidates)                                    AS in_msp_and_equip_okved,
 (SELECT count(*) FROM equip_candidates WHERE main_hit)                     AS equip_is_primary_activity,
 (SELECT count(*) FROM equip_candidates WHERE employees BETWEEN 10 AND 250) AS emp_10_250,
 (SELECT count(*) FROM equip_candidates WHERE main_hit AND employees BETWEEN 10 AND 250
    AND NOT is_new AND date_incl <= DATE '2023-09-05')                      AS tight;

\echo === TOP 30 (primary equipment activity, 10-250 emp, not new), by profit ===
SELECT inn, left(coalesce(name_short,company_name),42) AS name,
       rev_mln, profit_mln, margin_pct, employees, category,
       okved_main, left(region,22) AS region
FROM equip_candidates
WHERE main_hit AND employees BETWEEN 10 AND 250
  AND NOT is_new AND date_incl <= DATE '2023-09-05'
ORDER BY profit_mln DESC
LIMIT 30;
