# Развёртывание на VPS

1. Пользователь и каталог: `useradd -r madohr`, код в `/opt/mado_hr`.
2. Окружение: `python3 -m venv .venv && .venv/bin/pip install -e .`
3. Секреты: `/etc/mado-hr/mado-hr.env` (по образцу `.env.example`), права `600`, владелец `madohr`.
4. PostgreSQL: создать БД и пользователя, указать `DATABASE_URL=postgresql+asyncpg://...`.
5. Миграции: `.venv/bin/alembic upgrade head`.
6. systemd: скопировать `deploy/systemd/*.service` в `/etc/systemd/system/`, затем `systemctl enable --now mado-hr-api mado-hr-bot`.
7. nginx: проксировать `https://<домен>/api/` на `127.0.0.1:8000`, раздавать собранный Mini App. HTTPS обязателен (Telegram WebApp требует https).
8. `ALLOWED_ORIGINS` = домен Mini App, `WEBAPP_URL` = https-адрес Mini App.

## Проверка работы
- `curl -s http://127.0.0.1:8000/health/live` — процесс API жив.
- `curl -s http://127.0.0.1:8000/health/ready` — API видит базу (503, если нет). Именно его стоит проверять мониторингом.

## Бэкапы
Ежедневный `pg_dump` по таймеру systemd (03:00 по Ташкенту), хранится 14 дней.

```bash
sudo mkdir -p /var/backups/mado-hr && sudo chown madohr:madohr /var/backups/mado-hr && sudo chmod 700 /var/backups/mado-hr
sudo cp deploy/systemd/mado-hr-backup.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now mado-hr-backup.timer
sudo systemctl start mado-hr-backup.service   # первый бэкап сразу
journalctl -u mado-hr-backup.service -n 20      # результат
```

Настройки (в `/etc/mado-hr/mado-hr.env`, необязательно): `BACKUP_DIR` (по умолчанию `/var/backups/mado-hr`), `BACKUP_KEEP_DAYS` (по умолчанию 14).

Восстановление (сначала на тестовой базе!):
```bash
gunzip -c /var/backups/mado-hr/mado_hr_<время>.sql.gz | psql postgresql://user:pass@localhost:5432/mado_hr_restore
```

Дампы не коммитить — они в `.gitignore`. Копию стоит регулярно уносить с сервера (отдельный диск или хранилище).
