import logging
import aiohttp
import uuid
import asyncio
import pytz
import json
import os
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ConversationHandler, Application, CommandHandler, CallbackContext, CallbackQueryHandler, MessageHandler, filters
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8080")
SUPPORT_DONATION_URL = os.getenv("SUPPORT_DONATION_URL")

logging.basicConfig(
    level=logging.INFO,  # Уровень логирования
    format='%(asctime)s - %(levelname)s - %(message)s',  # Формат вывода
    handlers=[logging.StreamHandler()]  # Вывод в консоль
)

country_translation = {
    "Germany": "Германия 🇩🇪",
    "USA": "США 🇺🇸",
    "Italy": "Италия 🇮🇹"
}

WAITING_FOR_EMAIL = 1
WAITING_FOR_PASSWORD = 2
user_responses = {}
user_state = {}

WAITING_FOR_TARIFF = 1
WAITING_FOR_SERVER = 2
WAITING_FOR_CONFIRMATION = 3

def get_main_menu() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton("Мой тариф", callback_data='my_tariff'),
         InlineKeyboardButton("Тарифы", callback_data='select_tariff')],
        [InlineKeyboardButton("Регистрация", callback_data='register'),
         InlineKeyboardButton("Поддержка", callback_data='support')]
    ]
    if SUPPORT_DONATION_URL:
        keyboard.append([InlineKeyboardButton("💚 Поддержать Abaynda VPN", url=SUPPORT_DONATION_URL)])
    return InlineKeyboardMarkup(keyboard)
# Функция для отображения клавиатуры с кнопками при команде /start
async def start(update: Update, context: CallbackContext) -> None:
    reply_markup = get_main_menu()
    await update.message.reply_text(
        "Привет! Я твой VPN-бот. Выберите опцию:",
        reply_markup=reply_markup
    )

async def cleanup_user_state():
    while True:
        await asyncio.sleep(60 * 60)  # Каждые 60 минут
        user_state.clear()  # Очищаем состояние
        logging.info("Состояние пользователей очищено.")

# Шаг 1: Выбор тарифа
async def select_tariff(update: Update, context: CallbackContext) -> None:
    user_id = update.callback_query.from_user.id

    # Проверяем, зарегистрирован ли пользователь
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/check-user/{user_id}") as response:
            if response.status == 404:  # Если пользователь не найден
                await update.callback_query.answer()
                message = "Для того чтобы выбрать тариф, необходимо зарегистрироваться."
                keyboard = [
                    [InlineKeyboardButton("Зарегистрироваться", callback_data='register')],
                    [InlineKeyboardButton("Назад", callback_data='back_to_start')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                await update.callback_query.edit_message_text(message, reply_markup=reply_markup)
                return  # Прерываем выполнение, чтобы не продолжить выбор тарифа

        async with session.get(f"{API_BASE_URL}/user-info/{user_id}") as user_response:
            if user_response.status == 200:
                user_info = await user_response.json()
                await update.callback_query.answer()
                message = (
                    f"У вас уже активен тариф: {user_info['tariff']}\n"
                    f"Подписка действует до: {user_info['expires_at']}"
                )
                keyboard = [
                    [InlineKeyboardButton("Назад", callback_data='back_to_start')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                await update.callback_query.edit_message_text(message, reply_markup=reply_markup)
                return

    # Если пользователь зарегистрирован, продолжаем выбор тарифа
    await update.callback_query.answer()
    await update.callback_query.edit_message_text("Выберите тариф:")

    # Отправляем запрос к FastAPI для получения тарифов
    async with aiohttp.ClientSession() as session:
        try:
            async with session.get(f"{API_BASE_URL}/tariffs", timeout=10) as response:
                if response.status == 200:
                    tariffs = await response.json()
                    keyboard = [
                        [InlineKeyboardButton(f"{tariff['name']} - {tariff['price']} ₽",
                                              callback_data=f"tariff_{tariff['key']}")]
                        for tariff in tariffs
                    ]
                    keyboard.append([InlineKeyboardButton("Назад", callback_data='back_to_start')])
                    reply_markup = InlineKeyboardMarkup(keyboard)
                    await update.callback_query.edit_message_text("Выберите тариф:", reply_markup=reply_markup)
                else:
                    await update.callback_query.edit_message_text("Не удалось получить тарифы.")
        except asyncio.TimeoutError:
            await update.callback_query.edit_message_text("Ошибка: Тайм-аут при запросе тарифов.")
        except Exception as e:
            await update.callback_query.edit_message_text(f"Ошибка: {str(e)}")

async def send_instructions(user_id: int, promo_code_used: bool):
    """Отправка инструкции по подключению после успешной оплаты."""

    try:
        # Получаем данные о пользователе из API
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{API_BASE_URL}/user-info/{user_id}") as response:
                if response.status == 200:
                    user_info = await response.json()
                    connection_link = user_info.get("connection_link", "❌ Не найдена")
                    expires_at = user_info.get("expires_at", "неизвестно")
                    tariff = user_info.get("tariff", "неизвестен")
                else:
                    connection_link = "❌ Не найдена"
                    expires_at = "неизвестно"
                    tariff = "неизвестен"

        # Формируем сообщение
        instruction_message = (
            f"🎉 Поздравляем! Тариф <b>{tariff}</b> активирован.\n"
            f"📅 Действует до: <b>{expires_at}</b>\n\n"
            f"🔗 Ссылка для подключения:\n"
            f"<code>{connection_link}</code>\n\n"
            f"<b>Как подключиться:</b>\n"
            f"\t1.\tУдалите или отключите другие VPN-приложения. Одновременная работа нескольких VPN может мешать подключению.\n"
            f"\t2.\tУстановите клиент:\n"
            f"• <a href='https://outline-vpn.com/#download-outline'>Outline</a>\n"
            f"• V2BOX\n"
            f"\t3.\tРазрешите доступ приложению к настройкам устройства, если оно запросит.\n"
            f"\t4.\tДобавьте сервер:\n"
            f"• В Outline: откройте приложение → нажмите «Add server» → вставьте ссылку выше\n"
            f"• В V2BOX: скопируйте ссылку → откройте приложение → нажмите «+» → «Import v2ray URI from clipboard»\n"
            f"\t5.\tПодключитесь и наслаждайтесь свободным и безопасным интернетом!"
        )

        if promo_code_used:
            instruction_message += (
                "\n\n🎁 <i>Вы использовали промокод! Спасибо, что с нами.</i>\n\n⸻"
            )

        # Кнопка "Назад в меню"
        keyboard = [[InlineKeyboardButton("Назад в меню", callback_data="back_to_start")]]
        reply_markup = InlineKeyboardMarkup(keyboard)

        # Отправка
        bot_url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        post_data = {
            "chat_id": user_id,
            "text": instruction_message,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": reply_markup.to_dict()
        }

        async with aiohttp.ClientSession() as session:
            async with session.post(bot_url, json=post_data) as response:
                if response.status != 200:
                    logging.error(f"Ошибка при отправке инструкции: {response.status}, {await response.text()}")
                    raise HTTPException(status_code=500, detail="Ошибка при отправке инструкции")

                logging.info(f"Инструкция успешно отправлена пользователю {user_id}.")

    except Exception as e:
        logging.error(f"Ошибка при отправке инструкции: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при отправке инструкции")

# Шаг 2: Обработчик для выбора тарифа
async def handle_tariff_selection(update: Update, context: CallbackContext) -> None:
    # Извлекаем ключ тарифа
    tariff_key = update.callback_query.data[len("tariff_"):]
    user_id = update.callback_query.from_user.id

    # Обновляем или создаём состояние пользователя, не теряя другие поля (например, server_id)
    if user_id not in user_state:
        user_state[user_id] = {}

    user_state[user_id]['tariff_key'] = tariff_key  # Обновляем только tariff_key

    # Логирование состояния
    print(f"User state after selecting tariff: {user_state}")

    await update.callback_query.answer()

    # Отправляем запрос к FastAPI для получения серверов
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/servers") as response:
            if response.status == 200:
                servers = await response.json()
                keyboard = [
                    [InlineKeyboardButton(
                        f"{country_translation.get(server['country'], server['country'])}",
                        callback_data=f"server_{server['id']}")]
                    for server in servers
                ]
                keyboard.append([InlineKeyboardButton("Назад", callback_data='back_to_tariff')])
                reply_markup = InlineKeyboardMarkup(keyboard)
                await update.callback_query.edit_message_text("Выберите сервер:", reply_markup=reply_markup)
            else:
                await update.callback_query.edit_message_text("Не удалось получить серверы.")

# Шаг 3: Обработчик для выбора сервера
async def handle_server_selection(update: Update, context: CallbackContext) -> None:
    server_id = update.callback_query.data.split("_")[1]
    user_id = update.callback_query.from_user.id

    # Сохраняем выбранный сервер в состоянии пользователя
    user_state[user_id]['server_id'] = server_id
    await update.callback_query.answer()

    # Логирование для отладки
    logging.info(f"Selected server: {server_id}")

    # Получаем данные о тарифе и сервере из состояния пользователя
    tariff_key = user_state.get(user_id, {}).get('tariff_key')
    server_id = user_state.get(user_id, {}).get('server_id')

    if not tariff_key or not server_id:
        logging.error(f"Error: Missing tariff or server information. Tariff: {tariff_key}, Server: {server_id}")
        return

    # Получаем название тарифа на русском
    tariff_name = {
        'trial': 'Пробный (1 день)',
        'individual_month': 'Индивидуальный (1 месяц)',
        'premium_year': 'Премиум (1 год)',
        'individual_halfyear': 'Индивидуальный (6 месяцев)',
    }.get(tariff_key, "Неизвестный тариф")

    # Получаем информацию о сервере
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/servers") as response:
            if response.status == 200:
                servers = await response.json()
                selected_server = next((server for server in servers if str(server['id']) == server_id), None)
                if selected_server:
                    server_country = country_translation.get(selected_server['country'], selected_server['country'])
                else:
                    server_country = "Неизвестный сервер"
            else:
                server_country = "Не удалось получить данные о сервере"

    # Кнопки "Продолжить без промокода" и "Ввести промокод"
    keyboard = [
        [InlineKeyboardButton("Продолжить без промокода", callback_data='no_promo_code')],
        [InlineKeyboardButton("Ввести промокод", callback_data='enter_promo_code')],
        [InlineKeyboardButton("Назад", callback_data='back_to_server')] # Кнопка для возврата
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    message = f"Вы выбрали тариф {tariff_name} и сервер {server_country}. Выберите действие:"
    await update.callback_query.edit_message_text(message, reply_markup=reply_markup)

# Обработчик для кнопки "Назад" (Шаг 2) - Возврат на Шаг 1 (выбор тарифа), удаляя выбранный тариф
async def back_to_tariff(update: Update, context: CallbackContext) -> None:
    # Удаляем выбранный тариф, но сохраняем сервер
    user_state[update.callback_query.from_user.id].pop('server_id', None)
    user_state[update.callback_query.from_user.id].pop('tariff_key', None)
    await select_tariff(update, context)

# Обработчик для кнопки "Назад" (Шаг 3) - Возврат на Шаг 2, сохраняем выбранный тариф
async def back_to_server(update: Update, context: CallbackContext) -> None:
    await handle_tariff_selection(update, context)

# Обработчик для кнопки "Продолжить без промокода"
async def handle_no_promo_code(update: Update, context: CallbackContext) -> None:
    await update.callback_query.answer()
    user_id = update.callback_query.from_user.id
    tariff_key = user_state.get(user_id, {}).get('tariff_key')
    server_id = user_state.get(user_id, {}).get('server_id')

    # Вычисляем subscription_months
    if tariff_key == "trial":
        subscription_months = 0
    elif tariff_key == "individual_month":
        subscription_months = 1
    elif tariff_key == "individual_halfyear":
        subscription_months = 6
    elif tariff_key == "premium_year":
        subscription_months = 12
    else:
        subscription_months = 1  # дефолтное значение

    if not tariff_key or not server_id:
        await update.callback_query.edit_message_text("Ошибка: Тариф или сервер не выбран.")
        return

    # Генерация уникальной метки для платежа
    label = str(uuid.uuid4())

    logging.info(
        f"Создание платежа без промокода: {json.dumps({'label': label, 'tariff_key': tariff_key, 'user_id': user_id, 'server_id': server_id}, ensure_ascii=False)}")
    # Отправляем запрос на создание платежа без промокода
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{API_BASE_URL}/create-payment", json={
            "label": label,
            "tariff_key": tariff_key,
            "user_id": user_id,
            "server_id": server_id,
            "subscription_months": subscription_months
        }) as response:
            if response.status == 200:
                payment_info = await response.json()
                payment_url = payment_info.get("payment_url", "")
                message = f"Платеж успешно создан. Перейдите по следующей ссылке для оплаты: {payment_url}"
                label = payment_info.get("label")

                # Кнопка "Проверить платеж" после того, как пользователь оплатил
                keyboard = [
                    [InlineKeyboardButton("Проверить платеж", callback_data=f"check_payment_{label}")]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)

                await update.callback_query.edit_message_text(message, reply_markup=reply_markup)
            else:
                await update.callback_query.edit_message_text("Ошибка при создании платежа.")

async def check_payment(update: Update, context: CallbackContext) -> None:
    await update.callback_query.answer()
    user_id = update.callback_query.from_user.id
    callback_data = update.callback_query.data

    logging.info(f"Received callback_data: {callback_data}")

    parts = callback_data.split("_")
    if len(parts) < 3:
        await update.callback_query.answer("Ошибка: некорректные данные.")
        return

    label = "_".join(parts[2:])  # На случай, если в UUID есть подчёркивания
    logging.info(f"Проверка статуса платежа с label: {label}")

    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/payment-status?label={label}") as response:
            if response.status == 200:
                payment_status = await response.json()

                if payment_status["status"] == "success":
                    await update.callback_query.edit_message_text("✅ Платёж подтверждён! VPN активирован.")
                    await send_instructions(user_id, promo_code_used=False)

                else:
                    # Показываем кнопку "Проверить снова"
                    message = "⏳ Платёж пока не подтверждён. Вы можете проверить его снова через несколько секунд."
                    keyboard = [[InlineKeyboardButton("🔄 Проверить снова", callback_data=f"check_payment_{label}")]]
                    reply_markup = InlineKeyboardMarkup(keyboard)

                    await update.callback_query.edit_message_text(text=message, reply_markup=reply_markup)

            else:
                await update.callback_query.edit_message_text("🚫 Ошибка при проверке статуса платежа.")

async def check_payment_status_and_send_instructions(payment_label: str, user_id: int, update: Update):
    """Проверяем статус платежа и отправляем инструкцию после успешной оплаты."""

    logging.info(f"Проверка статуса платежа для метки {payment_label}")

    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/payment-status?label={payment_label}") as response:
            if response.status == 200:
                # Получаем данные о статусе платежа
                payment_status = await response.json()

                # Логируем полученный ответ
                logging.info(f"Ответ от API: {payment_status}")

                # Проверяем, что статус платежа успешный
                if payment_status["status"] == "success":
                    # Платеж успешен, отправляем инструкцию
                    logging.info(f"Платеж с меткой {payment_label} успешно обработан.")
                    await send_instructions(user_id, promo_code_used=False)
                else:
                    logging.error(f"Ошибка: Платеж с меткой {payment_label} не был завершён. Статус: {payment_status['status']}")
                    await update.callback_query.edit_message_text(f"Ошибка: Платеж не был завершён. Статус: {payment_status['status']}")
            else:
                logging.error(f"Ошибка при проверке статуса платежа для метки {payment_label}. Статус: {response.status}")
                await update.callback_query.edit_message_text("Ошибка при проверке статуса платежа.")

# Обработчик для кнопки "Ввести промокод"
async def handle_enter_promo_code(update: Update, context: CallbackContext) -> None:
    await update.callback_query.answer()
    user_id = update.callback_query.from_user.id

    # Получаем выбранные тариф и сервер
    tariff_key = user_state.get(user_id, {}).get('tariff_key')
    server_id = user_state.get(user_id, {}).get('server_id')

    # Запрашиваем у пользователя ввести промокод
    await update.callback_query.answer()
    message = "Введите промокод для применения скидки (или оставьте пустым):"

    # Кнопка "Назад" для возврата к действию
    keyboard = [
        [InlineKeyboardButton("Назад", callback_data='back_to_action_selection')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    # Отправляем сообщение с кнопкой "Назад"
    await update.callback_query.edit_message_text(message, reply_markup=reply_markup)

# Обработчик для кнопки "Назад"
async def back_to_action_selection(update: Update, context: CallbackContext) -> None:
    user_id = update.callback_query.from_user.id

    # Получаем выбранные тариф и сервер
    tariff_key = user_state.get(user_id, {}).get('tariff_key')
    server_id = user_state.get(user_id, {}).get('server_id')

    if not tariff_key or not server_id:
        await update.callback_query.edit_message_text("Ошибка: Тариф или сервер не выбран.")
        return

    # Возвращаем информацию о выбранном тарифе и сервере
    message = f"Вы выбрали тариф {tariff_key} и сервер {server_id}. Выберите действие:"

    # Кнопки для выбора действия
    keyboard = [
        [InlineKeyboardButton("Продолжить без промокода", callback_data='no_promo_code')],
        [InlineKeyboardButton("Ввести промокод", callback_data='enter_promo_code')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    # Отправляем обратно в меню выбора действия
    await update.callback_query.edit_message_text(message, reply_markup=reply_markup)

async def handle_promo_code(update: Update, context: CallbackContext) -> None:
    promo_code = update.message.text.strip()  # Убираем лишние пробелы
    user_id = update.message.from_user.id

    # Получаем данные о тарифе и сервере из состояния пользователя
    tariff_key = user_state.get(user_id, {}).get('tariff_key')
    server_id = user_state.get(user_id, {}).get('server_id')

    # Вычисляем subscription_months
    if tariff_key == "trial":
        subscription_months = 0
    elif tariff_key == "individual_month":
        subscription_months = 1
    elif tariff_key == "individual_halfyear":
        subscription_months = 6
    elif tariff_key == "premium_year":
        subscription_months = 12
    else:
        subscription_months = 1  # дефолтное значение

    label = str(uuid.uuid4())

    if not tariff_key:
        await update.message.reply_text("Ошибка: Тариф не выбран.")
        return

    logging.info("Создание платежа c промокодом: %s", json.dumps({
        "label": label,
        "tariff_key": tariff_key,
        "user_id": user_id,
        "server_id": server_id,
        "promo_code": promo_code
    }, ensure_ascii=False))

    if promo_code:  # Если промокод введён
        # Отправляем запрос на создание платежа с промокодом (без label!)
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{API_BASE_URL}/create-payment", json={
                "label": label,
                "tariff_key": tariff_key,
                "user_id": user_id,
                "server_id": server_id,
                "subscription_months": subscription_months,
                "promo_code": promo_code
            }) as response:
                if response.status == 200:
                    promo_info = await response.json()
                    payment_url = promo_info.get("payment_url", "")
                    label = promo_info.get("label")  # Используем возвращённый label

                    message = f"Промокод принят! \nПерейдите по следующей ссылке для оплаты: {payment_url}"

                    # Кнопка "Проверить платеж"
                    keyboard = [[InlineKeyboardButton("Проверить платеж", callback_data=f"check_payment_{label}")]]
                    reply_markup = InlineKeyboardMarkup(keyboard)

                    await update.message.reply_text(message, reply_markup=reply_markup)

                else:
                    promo_info = await response.json()
                    error_message = promo_info.get("detail", "Ошибка применения промокода.")
                    await update.message.reply_text(f"Ошибка: {error_message}")

    else:  # Если промокод не введён
        # Отправляем запрос на создание платежа без промокода (также без label)
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{API_BASE_URL}/create-payment", json={
                "label": label,
                "tariff_key": tariff_key,
                "user_id": user_id,
                "server_id": server_id,
                "subscription_months": 1
            }) as response:
                if response.status == 200:
                    payment_info = await response.json()
                    payment_url = payment_info.get("payment_url", "")
                    label = payment_info.get("label")  # Используем возвращённый label

                    message = f"Платеж успешно создан. Перейдите по следующей ссылке для оплаты: {payment_url}"

                    # Кнопка "Проверить платеж"
                    keyboard = [[InlineKeyboardButton("Проверить платеж", callback_data=f"check_payment_{label}")]]
                    reply_markup = InlineKeyboardMarkup(keyboard)

                    await update.message.reply_text(message, reply_markup=reply_markup)
                else:
                    await update.message.reply_text("Ошибка при создании платежа.")

# Обработчик для кнопки "Назад"
async def back_to_start(update: Update, context: CallbackContext) -> None:
    reply_markup = get_main_menu()
    await update.callback_query.answer()
    await update.callback_query.edit_message_text(
        "Привет! Я твой VPN-бот. Выберите опцию:",
        reply_markup=reply_markup
    )

# Обработчик для кнопки "Мой тариф"
async def my_tariff(update: Update, context: CallbackContext) -> None:
    user_id = update.callback_query.from_user.id

    # Отправляем асинхронный запрос к FastAPI серверу для получения информации о тарифе
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/user-info/{user_id}") as response:
            if response.status == 200:
                user_info = await response.json()  # Получаем ответ как JSON

                # Время уже должно быть в московском времени, если конвертация сделана в API
                expires_at_msk_str = user_info['expires_at']  # Используем время, уже конвертированное в API

                # Получаем ссылку на подключение, если она есть
                connection_link = user_info.get("connection_link", "Не доступна")

                selected_server = user_info.get('selected_server', 'Неизвестный сервер')

                # Формируем сообщение с тарифом и датой окончания подписки, а также ссылкой для подключения
                message = (
                    f"<b>Ваш тариф:</b> {user_info['tariff']}\n"
                    f"<b>Сервер:</b> {selected_server}\n"
                    f"<b>Дата окончания подписки:</b> {expires_at_msk_str}\n\n"
                    f"<b>Ссылка для подключения:</b>\n<code>{connection_link}</code>"
                )
            else:
                message = "Сейчас у вас нет действующего тарифа"

    # Отправляем информацию в чат с пользователем
    keyboard = [
        [InlineKeyboardButton("Назад", callback_data='back_to_start')]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.callback_query.answer()  # Быстро отвечаем
    await update.callback_query.edit_message_text(message, parse_mode='HTML', reply_markup=reply_markup)

async def support(update: Update, context: CallbackContext) -> None:
    await update.callback_query.answer()

    # Сообщение с контактными данными для поддержки
    message = "Для связи с поддержкой, пожалуйста, напишите на email abaynda.helper@gmail.com."

    # Добавляем кнопку "Назад"
    keyboard = [
        [InlineKeyboardButton("Назад", callback_data='back_to_start')]
    ]

    # Отправляем сообщение с кнопкой назад
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.callback_query.edit_message_text(message, reply_markup=reply_markup)


# Функция для начала регистрации
async def register(update: Update, context: CallbackContext) -> int:
    """Начало процесса регистрации, запрашиваем email, но сначала проверим, зарегистрирован ли пользователь."""
    user_id = update.callback_query.from_user.id
    username = update.callback_query.from_user.username or f"user_{user_id}"

    context.user_data['user_id'] = user_id
    context.user_data['username'] = username

    # Проверяем, зарегистрирован ли пользователь в системе
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{API_BASE_URL}/check-user/{user_id}") as response:
            if response.status == 200:
                # Если пользователь уже зарегистрирован
                message = "Вы уже зарегистрированы в системе."

                # Кнопка "Назад"
                keyboard = [
                    [InlineKeyboardButton("Назад", callback_data='back_to_start')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)

                # Отправляем сообщение с кнопкой назад
                await update.callback_query.answer()  # Ответ на запрос callback
                await update.callback_query.edit_message_text(message, reply_markup=reply_markup)
                return ConversationHandler.END  # Завершаем разговор

            elif response.status == 404:  # Если пользователь не найден в системе
                # Запрашиваем email
                await update.callback_query.answer()
                message = await update.callback_query.message.reply_text(
                    "Пожалуйста, введите ваш email для регистрации:")

                # Сохраняем ID системного сообщения
                if user_id not in user_responses:
                    user_responses[user_id] = {"messages": [], "user_messages": []}

                # Сохраняем системное сообщение (email запрос)
                user_responses[user_id]["messages"].append(message.message_id)
                user_responses[user_id]["user_messages"].append(message.message_id + 1)

                return WAITING_FOR_EMAIL  # Переход в состояние ожидания email
            else:
                # Обработка других ошибок
                message = "Произошла ошибка. Попробуйте позже."
                keyboard = [
                    [InlineKeyboardButton("Назад", callback_data='back_to_start')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)

                await update.callback_query.answer()
                await update.callback_query.edit_message_text(message, reply_markup=reply_markup)
                return ConversationHandler.END  # Завершаем разговор

# Функция для обработки email
async def handle_email(update: Update, context: CallbackContext) -> int:
    """Обрабатываем email пользователя."""
    email = update.message.text
    context.user_data['email'] = email  # Сохраняем email пользователя

    user_id = context.user_data.get('user_id')  # Получаем user_id из контекста

    if user_id is None:
        logging.error("user_id не найден в context.user_data")
        return ConversationHandler.END  # Завершаем разговор, если user_id отсутствует

    # Запрашиваем пароль
    message = await update.message.reply_text("Пожалуйста, введите ваш пароль:")

    # Сохраняем ID системного сообщения
    user_responses[user_id]["messages"].append(message.message_id)  # Сохраняем ID системного сообщения
    user_responses[user_id]["user_messages"].append(message.message_id + 1)  # Ответ пользователя (ID+1)

    return WAITING_FOR_PASSWORD  # Переход в состояние ожидания пароля

# Функция для получения пароля и регистрации
async def handle_password(update: Update, context: CallbackContext) -> int:
    password = update.message.text
    email = context.user_data.get('email')
    user_id = context.user_data.get('user_id')
    username = context.user_data.get('username')

    if not email:
        await update.message.reply_text("Произошла ошибка, пожалуйста, повторите регистрацию.")
        return ConversationHandler.END  # Завершаем разговор

    # Отправляем данные на сервер FastAPI для регистрации
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{API_BASE_URL}/create-user", json={
            "email": email,
            "password": password,
            "server_id": None,  # Задайте ID сервера
            "user_id": user_id,
            "username": username
        }) as response:
            if response.status == 200:
                # Логируем сообщения перед удалением
                logging.info(f"Сообщения системы: {user_responses[user_id]['messages']}")
                logging.info(f"Сообщения пользователя (ответы): {user_responses[user_id]['user_messages']}")

                # Удаляем все сообщения пользователя, связанные с регистрацией
                all_messages = user_responses[user_id]["messages"] + user_responses[user_id]["user_messages"]
                for msg_id in all_messages:
                    try:
                        # Удаляем сообщения пользователя и системные
                        await context.bot.delete_message(chat_id=update.message.chat_id, message_id=msg_id)
                        logging.info(f"Удалено сообщение с ID {msg_id}")
                    except Exception as e:
                        logging.error(f"Ошибка при удалении сообщения с ID {msg_id}: {e}")
                        # Попробуем повторить удаление через некоторое время
                        await asyncio.sleep(1)
                        try:
                            await context.bot.delete_message(chat_id=update.message.chat_id, message_id=msg_id)
                            logging.info(f"Удалено повторно сообщение с ID {msg_id}")
                        except Exception as e:
                            logging.error(f"Ошибка при повторном удалении сообщения с ID {msg_id}: {e}")

                # Отправляем новое сообщение с успешной регистрацией и кнопкой "Назад"
                keyboard = [
                    [InlineKeyboardButton("Назад", callback_data='back_to_start')]
                ]
                reply_markup = InlineKeyboardMarkup(keyboard)
                await update.message.reply_text("Вы успешно зарегистрированы!", reply_markup=reply_markup)

            else:
                await update.message.reply_text("Произошла ошибка при регистрации. Попробуйте снова.")
    return ConversationHandler.END  # Завершаем разговор

# Основной ConversationHandler
conversation_handler = ConversationHandler(
    entry_points=[CallbackQueryHandler(select_tariff, pattern='select_tariff')],
    states={
        WAITING_FOR_TARIFF: [CallbackQueryHandler(handle_tariff_selection, pattern='tariff_')],
        WAITING_FOR_SERVER: [CallbackQueryHandler(handle_server_selection, pattern='server_')],
        WAITING_FOR_CONFIRMATION: [CallbackQueryHandler(back_to_start, pattern='back_to_start')]
    },
    fallbacks=[CallbackQueryHandler(back_to_start, pattern='back_to_start')]
)


# Обработчик для кнопки "Назад", которая возвращает к выбору тарифа
async def back_to_tariff_selection(update: Update, context: CallbackContext) -> None:
    user_id = update.callback_query.from_user.id

    # Не удаляем тариф, а только сервер, чтобы сохранить выбор тарифа
    if user_id in user_state:
        user_state[user_id].pop('server_id', None)  # Удаляем только сервер

    # Возвращаемся к выбору тарифа
    await select_tariff(update, context)

# Функция для запуска бота
def main() -> None:
    application = Application.builder().token(TOKEN).build()

    loop = asyncio.get_event_loop()
    loop.create_task(cleanup_user_state())  # Фоновая задача для очистки состояния

    # Регистрируем обработчики команд
    application.add_handler(CommandHandler("start", start))

    # Регистрируем ConversationHandler для регистрации
    conversation_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(register, pattern='register')],  # Пример с per_user=True
        states={
            WAITING_FOR_EMAIL: [MessageHandler(filters.TEXT, handle_email)],
            WAITING_FOR_PASSWORD: [MessageHandler(filters.TEXT, handle_password)],
        },
        fallbacks=[]  # Добавьте fallback, если нужно
    )

    # Добавляем ConversationHandler в список обработчиков
    application.add_handler(conversation_handler)

    # Регистрируем обработчики кнопок
    application.add_handler(CallbackQueryHandler(my_tariff, pattern='my_tariff'))
    application.add_handler(CallbackQueryHandler(select_tariff, pattern='select_tariff'))
    application.add_handler(CallbackQueryHandler(handle_tariff_selection, pattern='tariff_'))
    application.add_handler(CallbackQueryHandler(handle_server_selection, pattern='server_'))
    application.add_handler(CallbackQueryHandler(back_to_action_selection, pattern='back_to_action_selection'))
    application.add_handler(CallbackQueryHandler(support, pattern='support'))
    application.add_handler(CallbackQueryHandler(register, pattern='register'))
    application.add_handler(CallbackQueryHandler(handle_no_promo_code, pattern='no_promo_code'))
    application.add_handler(CallbackQueryHandler(handle_enter_promo_code, pattern='enter_promo_code'))
    application.add_handler(CallbackQueryHandler(back_to_start, pattern='back_to_start'))
    application.add_handler(CallbackQueryHandler(back_to_tariff, pattern='back_to_tariff'))
    application.add_handler(CallbackQueryHandler(back_to_server, pattern='back_to_server'))
    application.add_handler(CallbackQueryHandler(check_payment, pattern='check_payment'))
    application.add_handler(CallbackQueryHandler(back_to_tariff_selection, pattern='back_to_tariff_selection'))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_promo_code))

    # Обработчики сообщений для email и пароля
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_email))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_password))

    application.run_polling()

if __name__ == '__main__':
    main()
