# Развёртывание на Hetzner

Целевая машина: Ubuntu 24.04, минимум **2 GB RAM** и **20 GB диска**.
Chromium с 3 контекстами занимает ~1.2 GB RAM; на машине с 1 GB worker будет
падать по OOM.

## 1. Система

```bash
apt update
apt install -y python3.12 python3.12-venv postgresql-16 git
adduser --system --group --home /opt/leadscanner leadscanner
```

Зависимости Chromium ставит сам Playwright:

```bash
sudo -u leadscanner /opt/leadscanner/.venv/bin/playwright install --with-deps chromium
```

## 2. База

```bash
sudo -u postgres psql -c "CREATE ROLE leadscanner LOGIN PASSWORD '<пароль>';"
sudo -u postgres psql -c "CREATE DATABASE leadscanner OWNER leadscanner;"
```

## 3. Код и окружение

```bash
git clone <repo> /opt/leadscanner
cd /opt/leadscanner
python3.12 -m venv .venv
.venv/bin/pip install -e .
cp .env.example .env      # и вписать DATABASE_URL
.venv/bin/alembic upgrade head
install -d -o leadscanner -g leadscanner /var/lib/leadscanner
```

## 4. Сервисы

```bash
cp deploy/leadscanner-*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now leadscanner-api leadscanner-worker leadscanner-outreach
```

`leadscanner-outreach` — поиск сайтов, черновики писем, отправка и ответы.
Без Chromium, ~100 MB RAM. Письма не уходят, пока в `.env` не задано
`OUTREACH_SEND_ENABLED=true` и SMTP.

Проверка:

```bash
systemctl status leadscanner-api leadscanner-worker
journalctl -u leadscanner-worker -f
curl -s localhost:8000/health
```

## 5. Доступ к сайтам-целям

Перед первым прогоном проверьте с самого сервера, открываются ли цели:

```bash
for d in milesta.ru elmetro.ru navtelecom.ru kront.com endomedium.ru; do
  printf "%-16s " "$d"
  curl -sS -o /dev/null -m 20 -w "%{http_code} %{time_total}s\n" -L "https://$d/"
done
```

На проверенном сервере hetz все пять открылись напрямую, поэтому
`SOURCES_PROXY_URL` там оставляем пустым. Прокси включайте только если часть
сайтов не отвечает — он замедляет загрузку страницы примерно в десять раз, и
тогда нужно поднять `PAGE_TIMEOUT` и `DOMAIN_TIMEOUT`.

## 6. Nginx (если нужен внешний доступ)

API слушает только `127.0.0.1:8000`. Наружу — через nginx с TLS и базовой
авторизацией: интерфейс содержит коммерческие данные и в открытый доступ
не предназначен.

## Обновление

В текущей первой версии production не является Git checkout. Доставляйте
проверенный рабочий каталог с машины разработки, затем применяйте миграцию и
перезапускайте сервисы:

```bash
cd /var/py/bizn/leadscanner
.venv/bin/pip install -e .
.venv/bin/alembic upgrade head
systemctl restart leadscanner-api leadscanner-worker leadscanner-outreach
curl -s localhost:8010/health
```

Локальный Git baseline находится в корне `bizn/`; `.env`, storage и исходные
выгрузки ФНС в него не попадают.

## Фактический прод (hetz)

Развёрнуто в `/var/py/bizn/leadscanner` — сервер общий (там же ФНС/МСП-данные
в той же БД `leadscanner`, другие проекты), выделенного пользователя нет,
всё крутится от root. Порт 8000 занят другим сервисом на машине — API слушает
**8010**. PostgreSQL на этой машине — нестандартный порт **5433**, слушает
только `localhost`. Юниты — те же файлы из этой папки, но без `User=`/`Group=`
(нет системного пользователя `leadscanner`) и с путями под `/var/py/bizn/leadscanner`.

Проверка:
```bash
ssh hetz systemctl status leadscanner-api leadscanner-worker
ssh hetz journalctl -u leadscanner-worker -f
curl -s http://178.104.150.180:8010/health
```

Для прямого доступа к рабочему интерфейсу установлен отдельный unit
`leadscanner-api-hetz.service`: API слушает `0.0.0.0:8010`. Интерфейс доступен
по адресу `http://178.104.150.180:8010/`. Это тестовая конфигурация без TLS и
авторизации; перед хранением чувствительных данных нужен reverse proxy с HTTPS
и входом по паролю.
