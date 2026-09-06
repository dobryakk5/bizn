# Pilot cohort

1. На `hetz` выполните `psql -p 5433 -d leadscanner -v cohort=pilot-2026-09 -v output=/var/py/bizn/pilot/pilot_candidates.csv -f /var/py/bizn/pilot/prepare_pilot_candidates.sql` и получите первые 200 кандидатов.
2. Найдите официальный сайт запросом «название ИНН официальный сайт». Подтверждайте его по ИНН в реквизитах либо минимум двум совпадениям из названия, региона, деятельности и контактов.
3. Сохраните URL и evidence, запустите `check_websites.py` прямо на `hetz`.
4. Запустите `/var/py/bizn/leadscanner/.venv/bin/python check_websites.py pilot_candidates.csv pilot_preflight.csv`.
5. Выполните `/var/py/bizn/leadscanner/.venv/bin/python build_import_csv.py pilot_preflight.csv pilot_import.csv 100`: в файл попадут только строки со статусом 2xx/3xx, evidence и уникальным доменом.
6. Импортируйте и поставьте cohort в очередь:

   ```bash
   curl -F file=@pilot_import.csv http://127.0.0.1:8010/api/companies/import
   curl -X POST http://127.0.0.1:8010/api/scans/batch \
     -H 'Content-Type: application/json' -d '{"cohort":"pilot-2026-09"}'
   ```

Сайты групп, каталоги, социальные сети и неоднозначные домены не используйте. Уже импортированные ИНН Lead Scanner исключаются самой SQL-выгрузкой.
