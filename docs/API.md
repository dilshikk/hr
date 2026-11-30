# API v1

Базовый путь: `/api/v1`. Авторизация: заголовок `Authorization: Bearer <token>`. Swagger отключён в продакшене.

## Авторизация
| Метод | Путь | Описание |
|---|---|---|
| POST | `/auth/telegram` | Тело `{init_data}` из Telegram WebApp. Возвращает `{token, role}`. Не более 10 попыток в минуту с IP (429) |
| POST | `/auth/logout` | Отзывает текущую сессию |
| GET | `/me` | Текущий пользователь: id, имя, роль, филиал |

## Кандидаты
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/candidates?stage=&q=&vacancy_id=&assignee_id=&limit=&offset=` | read | Список (только свой филиал, кроме Owner/HR Admin). `q` — поиск по ФИО (без учёта регистра) и по цифрам телефона |
| POST | `/candidates` | write_candidates | Создать: `full_name, phone?, branch_id, vacancy_id?, assignee_id?, notes?, confirm_duplicate?`. Вакансия из другого филиала или не открытая → 400. Кандидат с тем же телефоном в видимых филиалах → 409, повторить с `confirm_duplicate: true` |
| GET | `/candidates/{id}` | read | Карточка (+ `assignee_name`); чужой филиал → 404 |
| PATCH | `/candidates/{id}` | write_candidates | Частично: `full_name, phone, vacancy_id, assignee_id, notes`. `null` очищает поле. Ответственный должен быть активным сотрудником с доступом к филиалу кандидата → иначе 400. Новый ответственный получает сообщение в Telegram. Пишется `candidate.update` |
| GET | `/candidates/{id}/events` | read | История этапов: откуда, куда, причина, кто, когда (новые сверху, до 100) |
| GET | `/candidates/{id}/assignees` | write_candidates | Кого можно назначить ответственным |
| POST | `/candidates/{id}/stage` | write_candidates | `{stage, reason}`; недопустимый переход → 400; этап уже изменён другим → 409 |
| POST | `/candidates/{id}/reminder` | write_candidates | `{next_contact_at, note}`; время с часовым поясом; `null` снимает напоминание |

Телефон приводится к виду `+998901234567`: понимаются `90 123 45 67`, `8 90 123 45 67`, `998…`, `00998…`, скобки и дефисы. Номера других стран — с `+`. Неверный номер → 400.

## Документы кандидата
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/candidates/{id}/documents` | read | Список файлов: имя, тип, размер, `sha256`, кто и когда загрузил (новые сверху) |
| POST | `/candidates/{id}/documents` | write_candidates | `multipart/form-data`, поле `file`. Только PDF, JPG, PNG — тип определяется по содержимому (иначе 415). До 5 МБ (иначе 413), пустой → 400, не больше 20 файлов на кандидата → 400. Пишется `document.upload` |
| GET | `/candidates/{id}/documents/{doc_id}` | read | Скачать (`Content-Disposition: attachment`, `Cache-Control: no-store`). Пишется `document.download` |
| DELETE | `/candidates/{id}/documents/{doc_id}` | write_candidates | Удалить запись и файл → 204. Пишется `document.delete` |

Чужой филиал или документ другого кандидата → 404. Файлы лежат в `UPLOAD_DIR` под случайными именами и отдаются только через API; исходное имя очищается от путей и получает расширение по настоящему типу.

## Вакансии
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/vacancies` | read | Список по филиалу |
| POST | `/vacancies` | write_vacancies | Создать: `title, branch_id, description?`. Создаётся со статусом `draft` |
| POST | `/vacancies/{id}/status` | write_vacancies | `{status}`: `draft → open/closed`, `open → closed`, `closed → open`; иное → 400 |

Кандидатов можно привязывать только к вакансиям со статусом `open`.

## Сотрудники
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/employees?limit=&offset=` | manage_users | Список сотрудников |
| PATCH | `/employees/{id}` | manage_users | `{role?, branch_id?, is_active?}`; `branch_id: 0` — снять филиал |

Правила: себя менять нельзя; HR Admin не может трогать Owner/HR Admin и назначать эти роли; Owner — без ограничений. После изменения все сессии сотрудника отзываются.

## Филиалы
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/branches` | read | Список филиалов |
| POST | `/branches` | manage_branches (только Owner) | `{name}`; дубликат → 409 |

## Отчёты
| Метод | Путь | Право | Описание |
|---|---|---|---|
| GET | `/reports/summary?date_from=&date_to=&branch_id=` | read | Сводка за период (даты `YYYY-MM-DD` по Ташкенту, по умолчанию последние 30 дней, не длиннее 366 дней, не в будущем → иначе 400) |
| GET | `/reports/candidates.csv?date_from=&date_to=&branch_id=` | export | CSV кандидатов, созданных за период (`;`, UTF-8 с BOM, до 10 000 строк → иначе 400). Каждая выгрузка пишется в журнал (`report.export`) |

`branch_id` учитывается только для Owner и HR Admin; остальные роли всегда получают свой филиал, без филиала — пустой отчёт.

Поля сводки:
- `created` — кандидатов создано за период;
- `reached` — сколько из них хоть раз дошли до каждого этапа (по истории переходов);
- `current` — на каком этапе они сейчас;
- `conversions` — конверсия между этапами `new → review → contact → interview → offer → hired` в процентах (`null`, если не с чего считать);
- `hired_in_period`, `median_days_to_hire` — наймы, оформленные в периоде, и медиана дней от создания до найма;
- `rejection_reasons` — 10 самых частых причин отказа за период (регистр и пробелы не различаются).

В CSV значения, начинающиеся с `= + - @`, экранируются апострофом (защита от формул в Excel).

## Заготовки (без эндпоинтов)
`/admin`.

## Служебное
`GET /health/live` → `{status: "ok"}`.

## Коды ошибок
401 — нет/недействительная сессия; 403 — нет прав или доступ закрыт; 404 — не найдено (в т.ч. чужой филиал); 400 — неверные данные; 409 — конфликт (в т.ч. возможный дубль кандидата); 413 — файл слишком большой; 415 — неподдерживаемый тип файла; 429 — слишком много попыток.
