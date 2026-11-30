#!/usr/bin/env bash
# Ежедневный бэкап PostgreSQL. Запускается таймером mado-hr-backup.timer от пользователя madohr.
# Берёт DATABASE_URL из окружения (EnvironmentFile в systemd), пишет сжатый дамп в BACKUP_DIR
# и удаляет дампы старше BACKUP_KEEP_DAYS. Ненулевой код выхода = неудачный бэкап (видно в journalctl).
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/var/backups/mado-hr}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"

if [[ -z "${DATABASE_URL:-}" ]]; then
  echo "DATABASE_URL не задан" >&2
  exit 1
fi

# pg_dump не понимает драйвер SQLAlchemy: postgresql+asyncpg:// -> postgresql://
PG_URL="${DATABASE_URL/postgresql+asyncpg:\/\//postgresql://}"
if [[ "$PG_URL" != postgresql://* ]]; then
  echo "Бэкап поддерживает только PostgreSQL" >&2
  exit 1
fi

umask 077  # дамп содержит персональные данные кандидатов: читать может только владелец
mkdir -p "$BACKUP_DIR"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
tmp="$BACKUP_DIR/.mado_hr_$stamp.sql.gz.part"
out="$BACKUP_DIR/mado_hr_$stamp.sql.gz"

# Пишем во временный файл: недописанный дамп не должен выглядеть как успешный.
pg_dump --no-owner --no-privileges "$PG_URL" | gzip -9 > "$tmp"
gzip -t "$tmp"
mv "$tmp" "$out"

find "$BACKUP_DIR" -maxdepth 1 -name 'mado_hr_*.sql.gz' -mtime +"$BACKUP_KEEP_DAYS" -delete

echo "Бэкап готов: $out ($(du -h "$out" | cut -f1))"
