# FaktOps
Маркетинговый сайт и приём входящих лидов. Python / FastAPI / Uvicorn.

## Запуск
Python 3.11+. Из каталога faktops:
```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app:app --host 127.0.0.1 --port 8000
```
Для локального теста добавьте http://127.0.0.1:8000 в ALLOWED_ORIGINS. Главная: /; пилот: /pilot.html. Исходники и конфигурация не публичны.

## Общая БД leadscanner
Используется существующая база leadscanner на Hetzner (по документации порт 5433; проверьте pg_lsclusters). Отдельная база не создаётся. Входящая заявка в одной транзакции создаёт запись companies со статусом NEW, cohort=faktops-inbound, url/domain/scan_status=NULL и связанную запись faktops_leads с контактами, описанием и состоянием доставки Telegram. Сайт и ИНН не выдумываются. Отдельная заявка без установленной идентичности компании — отдельный лид; автоматического объединения по названию или контакту нет. В операторском интерфейсе /?cohort=faktops-inbound доступен список; в карточке — контакт, задача и возможность вручную указать проверенный сайт. Без сайта скан не запускается. Если домен занят, требуется ручное сопоставление; существующие записи не перезаписываются.

Перед включением новой формы:
1. Убедитесь, что внутренний интерфейс leadscanner защищён авторизацией Nginx и порт 8010 слушает только loopback (deploy/leadscanner-loopback.conf или обновлённый unit leadscanner-api-hetz.service). Не публикуйте контакты лидов на открытом порту.
2. Обновите leadscanner, сделайте резервную копию БД, примените миграции из /var/py/bizn/leadscanner существующим владельцем БД: `.venv/bin/alembic upgrade head`. Новая миграция d9f4b7c21a60.
3. Подключите сервис FaktOps с отдельной минимально привилегированной ролью faktops, не с паролем владельца leadscanner. Пример для локального Unix socket / peer и системного пользователя faktops. Создать роль только если отсутствует:
```sh
sudo -u postgres psql -p 5433 -d leadscanner -c 'CREATE ROLE faktops LOGIN;'
sudo -u postgres psql -p 5433 -d leadscanner -v ON_ERROR_STOP=1 -f /var/www/faktops/deploy/lead_grants.sql
```
Создайте /etc/faktops/database.env (root:root, 0600):
```ini
FAKTOPS_DATABASE_URL=postgresql://faktops@/leadscanner?host=/var/run/postgresql&port=5433
```
Если peer не настроен, используйте отдельный пароль и локальный TCP с SCRAM. Не открывайте PostgreSQL наружу.
4. Обновите зависимости FaktOps, установите unit deploy/faktops.service, перезапустите leadscanner API и FaktOps. Проверьте /health, тестовую заявку и карточку. Если ранее использовались SQLite или отдельная БД faktops, сначала сохраните и вручную перенесите старые заявки; автоматического импорта нет. Не удаляйте старое хранилище без проверки.

## Telegram
POST /api/lead сохраняет лид в общей БД; успех означает сохранение, а не доставку уведомления. Обязательны контакт (Telegram @username или телефон) и согласие. Остальные поля необязательны.
1. Создайте бота через @BotFather, откройте с ним личный чат и нажмите Start.
2. Получите числовой chat.id из Bot API getUpdates после отправки сообщения. Токен не публикуйте.
3. Создайте /etc/faktops/telegram.env (root:root, 0600) с TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID.
4. Перезапустите faktops и проверьте получение тестовой заявки.

При сбое Telegram заявки остаются в БД; повторные попытки с задержкой до часа. Возможны повторные уведомления с тем же номером при сетевом сбое после фактического принятия сообщения. Лиды не удаляются автоматически после доставки; срок хранения согласуйте с оператором данных и удаляйте записи, когда цель обработки исчерпана. Удаление компании каскадно удаляет сведения заявки; копии в Telegram и резервных копиях требуют отдельного удаления.

Проверка очереди без персональных данных:
```sh
sudo -u postgres psql -p 5433 -d leadscanner -c 'SELECT count(*) FROM faktops_leads WHERE sent IS NULL;'
```
Тесты FaktOps: python -m unittest discover -s tests; для интеграционных тестов задайте TEST_DATABASE_URL на отдельную тестовую БД. Не используйте production.
До запуска согласуйте реквизиты оператора данных, сроки хранения и правовые основания обработки, включая Telegram и размещение данных. privacy.html — информационное уведомление, не завершённая юридическая политика.
