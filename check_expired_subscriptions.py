import json
import subprocess
import paramiko 
import logging
import os
from telegram import Bot
from datetime import datetime
from sqlalchemy.orm import Session
from models import PaymentDB, UserDB, ServerDB
from db import get_db  # Импортируем функцию для получения сессии
import asyncio
from dotenv import load_dotenv

load_dotenv()

# Путь к конфигу
SHADOWSOCKS_CONFIG_PATH = os.getenv("SHADOWSOCKS_CONFIG_PATH", "/etc/shadowsocks-rust.json")
SSH_KEY_PATH = os.getenv("SSH_KEY_PATH", "~/.ssh/id_rsa")

DEFAULT_SERVER_CONFIGS = {
    1: {"ip": "203.0.113.10", "user": "ssh_user"},
    2: {"ip": "203.0.113.11", "user": "ssh_user"},
    3: {"ip": "203.0.113.12", "user": "ssh_user"}
}


def load_server_configs():
    raw_servers = os.getenv("VPN_SERVERS_JSON")
    if not raw_servers:
        return DEFAULT_SERVER_CONFIGS

    try:
        return {int(key): value for key, value in json.loads(raw_servers).items()}
    except (TypeError, ValueError, json.JSONDecodeError):
        logging.warning("Invalid VPN_SERVERS_JSON value. Falling back to example server config.")
        return DEFAULT_SERVER_CONFIGS


SERVERS = load_server_configs()

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
bot = Bot(token=TOKEN) if TOKEN else None

async def send_subscription_expired_notification(user_id: int, db: Session):
    """Функция для отправки уведомления о завершении подписки."""
    try:
        # Получаем информацию о пользователе по его ID
        user = db.query(UserDB).filter(UserDB.id == user_id).first()

        if not user:
            logging.error(f"Пользователь с ID {user_id} не найден в базе данных.")
            return

        # Формируем сообщение
        message = "Ваша подписка на VPN закончилась. Пожалуйста, продлите её для продолжения использования."

        # Отправляем сообщение в Telegram
        if not bot:
            logging.warning("TELEGRAM_BOT_TOKEN is not configured. Notification was not sent.")
            return

        await bot.send_message(chat_id=user_id, text=message)
        logging.info(f"Уведомление отправлено пользователю {user_id}.")
    except Exception as e:
        logging.error(f"Ошибка при отправке уведомления пользователю {user_id}: {e}")

# Функция для удаления пользователя из конфигурации Shadowsocks
def remove_user_from_shadowsocks(user: UserDB, db: Session):
    """Удаление пользователя из конфигурации Shadowsocks"""
    try:
        # Получаем сервер по server_id
        server = db.query(ServerDB).filter(ServerDB.id == user.server_id).first()

        if not server:
            logging.error(f"Сервер с ID {user.server_id} не найден в базе данных.")
            return False

        # Получаем IP сервера
        server_ip = server.ip

        local_ip = subprocess.getoutput("hostname -I | awk '{print $1}'").strip()

        if server_ip == local_ip:
            logging.info(f"Удаляем пользователя {user.username} локально на сервере {server_ip}")
            return update_shadowsocks_config_remove(user.vpn_key)
        else:
            logging.info(f"Подключаемся к серверу {server_ip} через SSH для удаления пользователя {user.username}...")
            return update_shadowsocks_via_ssh_remove(server_ip, user.vpn_key)

    except Exception as e:
        logging.error(f"Ошибка при удалении пользователя {user.username}: {e}")
        return False

# Локальное обновление Shadowsocks для удаления пользователя
def update_shadowsocks_config_remove(vpn_key: str):
    """ Локальное обновление Shadowsocks для удаления пользователя """
    try:
        with open(SHADOWSOCKS_CONFIG_PATH, "r") as f:
            config = json.load(f)

        if "servers" not in config:
            logging.error("Ошибка: В конфиге Shadowsocks отсутствует ключ 'servers'")
            return False

        # Ищем сервер по vpn_key и удаляем
        servers_to_remove = [server for server in config["servers"] if server.get("password") == vpn_key]

        if not servers_to_remove:
            logging.warning(f"Пользователь с vpn_key {vpn_key} не найден в конфиге Shadowsocks.")
            return False

        # Удаляем сервер
        config["servers"] = [server for server in config["servers"] if server.get("password") != vpn_key]

        with open(SHADOWSOCKS_CONFIG_PATH, "w") as f:
            json.dump(config, f, indent=4)

        subprocess.run(["sudo", "systemctl", "restart", "shadowsocks-rust"], check=True)
        logging.info(f"Пользователь с vpn_key {vpn_key} успешно удален из конфигурации Shadowsocks.")

        return True

    except Exception as e:
        logging.error(f"Ошибка при обновлении Shadowsocks для удаления пользователя с vpn_key {vpn_key}: {e}")
        return False

# Обновление Shadowsocks на удалённом сервере через SSH для удаления пользователя
def update_shadowsocks_via_ssh_remove(server_ip: str, vpn_key: str):
    """ Обновление Shadowsocks на удалённом сервере через SSH для удаления пользователя """
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        ssh.connect(hostname=server_ip, username=os.getenv("SSH_USER", "ssh_user"), key_filename=os.path.expanduser(SSH_KEY_PATH))

        # Читаем конфиг Shadowsocks
        _, stdout, _ = ssh.exec_command(f"cat {SHADOWSOCKS_CONFIG_PATH}")
        config_json = stdout.read().decode()

        if not config_json.strip():
            logging.error(f"Ошибка: Не удалось получить конфиг Shadowsocks на {server_ip}")
            return False

        config = json.loads(config_json)
        if "servers" not in config:
            logging.error(f"Ошибка: В конфиге Shadowsocks на {server_ip} отсутствует ключ 'servers'")
            return False

        # Ищем и удаляем пользователя по vpn_key (password)
        servers_to_remove = [server for server in config["servers"] if server.get("password") == vpn_key]

        if not servers_to_remove:
            logging.warning(f"Пользователь с vpn_key {vpn_key} не найден в конфиге Shadowsocks на {server_ip}.")
            return False

        # Удаляем найденных пользователей
        config["servers"] = [server for server in config["servers"] if server.get("password") != vpn_key]

        new_config = json.dumps(config, indent=4)
        ssh.exec_command(f"echo '{new_config}' | sudo tee {SHADOWSOCKS_CONFIG_PATH}")

        # Перезапуск Shadowsocks
        ssh.exec_command("sudo systemctl restart shadowsocks-rust")

        logging.info(f"Пользователь с vpn_key {vpn_key} успешно удален на сервере {server_ip} из конфигурации Shadowsocks.")

        return True

    except Exception as e:
        logging.error(f"Ошибка при удалении пользователя с vpn_key {vpn_key} на {server_ip}: {e}")
        return False

    finally:
        ssh.close()

# Функция для проверки истекших подписок
def check_and_update_user_status(db: Session):
    logging.info("🔄 Проверка и обновление статуса пользователей...")

    try:
        # 1. Обрабатываем всех пользователей, у которых есть успешные платежи
        all_payments = db.query(PaymentDB).filter(PaymentDB.status == "success").all()
    except Exception as e:
        logging.error(f"❌ Ошибка при получении платежей: {e}")
        return

    if not all_payments:
        logging.info("ℹ️ Нет успешных платежей для обработки.")
    else:
        for payment in all_payments:
            try:
                user = db.query(UserDB).filter(UserDB.id == payment.user_id).first()

                if not user:
                    logging.warning(f"⚠️ Пользователь с ID {payment.user_id} не найден.")
                    continue

                if user.status == "inactive":
                    logging.info(f"↪️ Пользователь {user.username} уже неактивен, пропускаем.")
                    continue

                if payment.end_at and payment.end_at < datetime.now():
                    logging.info(f"⛔ Подписка пользователя {user.username} истекла. Деактивируем.")
                    payment.status = "success(expired)"  # Обновляем статус платежа на "success(expired)"
                    db.commit()

                    remove_user_from_shadowsocks(user, db)

                    user.status = "inactive"
                    user.vpn_key = None
                    user.server_id = None
                    user.tariff_key = None
                    user.expires_at = None
                    db.commit()

                    send_subscription_expired_notification(user.id)

                elif user.status != "active":
                    logging.info(f"✅ Подписка {user.username} активна. Обновляем статус.")
                    user.status = "active"
                    db.commit()

            except Exception as e:
                logging.error(f"❌ Ошибка при обработке пользователя с ID {payment.user_id}: {e}")
                db.rollback()

    # 2. Обрабатываем отдельно активных пользователей, которых нет в списке платежей
    logging.info("🔍 Проверка всех активных пользователей без активных платежей...")

    active_users = db.query(UserDB).filter(UserDB.status == "active").all()

    for user in active_users:
        try:
            latest_payment = db.query(PaymentDB).filter(
                PaymentDB.user_id == user.id,
                PaymentDB.status == "success"
            ).order_by(PaymentDB.end_at.desc()).first()

            if not latest_payment or (latest_payment.end_at and latest_payment.end_at < datetime.now()):
                logging.info(f"🔁 {user.username} не имеет активной подписки. Сбрасываем доступ.")

                remove_user_from_shadowsocks(user, db)

                user.status = "inactive"
                user.vpn_key = None
                user.server_id = None
                user.tariff_key = None
                user.expires_at = None
                db.commit()

                send_subscription_expired_notification(user.id)

        except Exception as e:
            logging.error(f"❌ Ошибка при доп. проверке {user.username}: {e}")
            db.rollback()

# Запуск функции проверки истекших подписок
if __name__ == "__main__":
    db_generator = get_db()
    db = next(db_generator)  # Извлекаем сессию из генератора
    try:
        check_and_update_user_status(db)
    finally:
        db.close()
