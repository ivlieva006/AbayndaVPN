# Abaynda VPN Bot

Это один из моих старых pet-проектов: Telegram-бот для покупки VPN-подписки, выдачи доступа и проверки статуса тарифа.

Я делала его как практический проект, чтобы собрать вместе несколько вещей: Telegram-бота, backend на FastAPI, базу данных, платежи и автоматическую выдачу VPN-конфига. Сейчас я оставляю этот репозиторий как пример того, что я делала раньше, а не как готовый production-сервис.

## Как это выглядело

Профиль Telegram-бота:

![Профиль Telegram-бота](assets/screenshots/bot-profile.png)

Стартовое меню:

![Стартовое меню Telegram-бота](assets/screenshots/start-menu.png)

После подтверждения оплаты бот показывал активный тариф, сервер и ссылку для подключения:

![Подтверждение оплаты и активированная VPN-подписка](assets/screenshots/payment-confirmed.png)

## Что я реализовала

- Telegram-бота с меню, регистрацией, выбором тарифа и сервера.
- Backend на FastAPI для работы с пользователями, тарифами, платежами и webhook.
- Хранение пользователей, платежей, серверов и подписок в PostgreSQL через SQLAlchemy.
- Генерацию платежных ссылок YooMoney и обработку уведомлений об оплате.
- Активацию VPN-доступа после успешной оплаты.
- Проверку истекших подписок и отключение неактивных пользователей.
- Работу с Shadowsocks-конфигом локально или через SSH.

## Из чего состоит проект

```text
.
├── main.py                         # FastAPI-приложение и основная backend-логика
├── tg_bot.py                       # основной Telegram-бот
├── db.py                           # подключение к PostgreSQL
├── models.py                       # SQLAlchemy-модели
├── init_db.py                      # создание таблиц
├── check_expired_subscriptions.py  # проверка истекших подписок
├── requirements.txt                # зависимости проекта
└── .env.example                    # пример переменных окружения
```

## Как запустить локально

Нужны Python 3.9+ и PostgreSQL.

Сначала установить зависимости:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Потом создать локальный `.env`:

```bash
cp .env.example .env
```

В `.env` нужно указать свои значения:

- `DATABASE_URL`
- `TELEGRAM_BOT_TOKEN`
- `YOOMONEY_TOKEN`
- `YOOMONEY_RECEIVER`
- `YOOMONEY_SECRET_KEY`
- `VPN_SERVERS_JSON`
- `SSH_KEY_PATH`

Создать таблицы:

```bash
python init_db.py
```

Запустить API:

```bash
uvicorn main:app --host 127.0.0.1 --port 8080 --reload
```

Swagger-документация будет доступна по адресу:

```text
http://127.0.0.1:8080/docs
```

В отдельном терминале можно запустить бота:

```bash
source .venv/bin/activate
python tg_bot.py
```

## Переменные окружения

Я вынесла токены, пароли, IP-адреса и SSH-пути из кода в переменные окружения, чтобы проект можно было безопасно показывать на GitHub.

| Переменная | Для чего нужна |
| --- | --- |
| `DATABASE_URL` | строка подключения к PostgreSQL |
| `API_BASE_URL` | адрес FastAPI API для Telegram-бота |
| `TELEGRAM_BOT_TOKEN` | токен Telegram-бота |
| `SUPPORT_DONATION_URL` | необязательная ссылка для кнопки поддержки |
| `YOOMONEY_TOKEN` | токен YooMoney |
| `YOOMONEY_RECEIVER` | номер получателя YooMoney |
| `YOOMONEY_SECRET_KEY` | секрет для проверки YooMoney webhook |
| `PAYMENT_SUCCESS_URL` | URL возврата после оплаты |
| `SHADOWSOCKS_CONFIG_PATH` | путь к конфигу Shadowsocks |
| `SSH_KEY_PATH` | путь к SSH-ключу |
| `SSH_USER` | SSH-пользователь по умолчанию |
| `VPN_SERVERS_JSON` | список VPN-серверов в JSON |
| `AUTO_CREATE_TABLES` | автоматическое создание таблиц при импорте приложения |

Пример `VPN_SERVERS_JSON`:

```json
{
  "1": {"ip": "203.0.113.10", "user": "ssh_user"},
  "2": {"ip": "203.0.113.11", "user": "ssh_user"}
}
```

## Что я бы улучшила сейчас

Если бы я развивала этот проект дальше, я бы в первую очередь:

- разделила backend-логику по модулям;
- добавила Alembic-миграции вместо ручного создания таблиц;
- покрыла тестами оплату, webhook и активацию подписки;
- добавила Docker Compose для API и PostgreSQL;
- аккуратнее оформила работу с Shadowsocks и SSH;
- отдельно описала сценарии ошибок для пользователя в Telegram-боте.

## Важно

Это архивный pet-проект. Он показывает идею, структуру и мой опыт работы с Telegram Bot API, FastAPI, SQLAlchemy и платежной логикой, но перед реальным использованием его нужно дорабатывать и дополнительно проверять безопасность.

