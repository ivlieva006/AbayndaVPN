from fastapi import FastAPI, HTTPException, Depends, Request, Header, BackgroundTasks
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import create_engine, Column, Integer, String, Float, TIMESTAMP, ForeignKey, Boolean
from sqlalchemy.orm import sessionmaker, Session, declarative_base, relationship
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import func
import check_expired_subscriptions
from datetime import timedelta, datetime
from typing import Optional
from db import get_db
from fastapi.middleware.cors import CORSMiddleware
import time
import asyncio
import aiohttp
import subprocess
import secrets
import paramiko
import json
import uuid
import logging
import os
from typing import List
import hashlib
import pytz
from pytz import timezone
from dotenv import load_dotenv

load_dotenv()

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

SHADOWSOCKS_CONFIG_PATH = os.getenv("SHADOWSOCKS_CONFIG_PATH", "/etc/shadowsocks-rust.json")
SSH_KEY_PATH = os.getenv("SSH_KEY_PATH", "~/.ssh/id_rsa")

# Конфигурация базы данных
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://vpn_user:change-me@localhost/vpn_db")
engine = create_engine(
    DATABASE_URL,
    pool_size=30,         # больше базовых соединений
    max_overflow=50,      # сколько можно "временно" открыть сверху
    pool_timeout=30,
    pool_pre_ping=True
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Конфигурация YooMoney
YOOMONEY_TOKEN = os.getenv("YOOMONEY_TOKEN", "")
RECEIVER = os.getenv("YOOMONEY_RECEIVER", "")
SECRET_KEY = os.getenv("YOOMONEY_SECRET_KEY", "")
PAYMENT_SUCCESS_URL = os.getenv("PAYMENT_SUCCESS_URL", "https://example.com/payment-success")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()]
)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_config_data():
    # Пример данных конфигурации (реализуйте фактическое чтение из файла или базы данных)
    with open(SHADOWSOCKS_CONFIG_PATH, 'r') as f:
        config_data = json.load(f)
    return config_data

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:3001"],  # можно ["*"] для разработки
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Модели базы данных
class ServerDB(Base):
    __tablename__ = "servers"
    id = Column(Integer, primary_key=True, index=True)
    country = Column(String, index=True)
    ip = Column(String, unique=True, index=True)
    port = Column(Integer)
    load = Column(Float)
    payments = relationship("PaymentDB", back_populates="server")

class PaymentDB(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    label = Column(String, unique=True, index=True)
    tariff_key = Column(String, nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(String, default="pending")
    created_at = Column(TIMESTAMP, server_default=func.now())
    server_id = Column(Integer, ForeignKey("servers.id"))
    start_at = Column(TIMESTAMP, nullable=True)  # Время начала действия тарифа
    end_at = Column(TIMESTAMP, nullable=True)  # Время окончания действия тарифа
    # Можно добавить связи с другими таблицами, если нужно
    user = relationship("UserDB", back_populates="payments")
    server = relationship("ServerDB", back_populates="payments")

class TariffDB(Base):
    __tablename__ = "tariffs"
    id = Column(Integer, primary_key=True, index=True)
    key = Column(String, unique=True, index=True)
    name = Column(String)
    devices = Column(Integer)
    price = Column(Float)
    duration = Column(Integer)

class PromoCodeDB(Base):
    __tablename__ = "promo_codes"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String, unique=True, index=True)
    discount_percentage = Column(Float, nullable=True)  # Скидка в процентах
    days_free = Column(Integer, nullable=True)  # Бесплатные дни
    min_subscription_months = Column(Integer, nullable=False)  # Минимальный срок подписки
    is_active = Column(Boolean, default=True)  # Признак активности промокода
    usage_count = Column(Integer, default=0)  # Количество использований
    max_usage_count = Column(Integer, nullable=False)  # Максимальное количество использований
    # Добавляем связь с таблицей UserPromoCodeUsageDB
    user_usages = relationship("UserPromoCodeUsageDB", back_populates="promo_code")

class UserPromoCodeUsageDB(Base):
    __tablename__ = "user_promo_code_usage"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"))
    promo_code_id = Column(Integer, ForeignKey("promo_codes.id"))
    used_at = Column(TIMESTAMP, default=func.now())  # Дата и время использования промокода
    # Связь с пользователем
    user = relationship("UserDB", back_populates="promo_code_usages")
    # Связь с промокодом
    promo_code = relationship("PromoCodeDB", back_populates="user_usages")


class UserDB(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, unique=True, index=True)
    vpn_key = Column(String)
    password = Column(String, nullable=True)
    server_id = Column(Integer, ForeignKey("servers.id"))
    tariff_key = Column(String)
    expires_at = Column(TIMESTAMP, nullable=True)  # Срок действия подписки
    device_limit = Column(Integer, default=1)  # Пример: ограничение на количество устройств
    status = Column(String, default="inactive", nullable=False)
    email = Column(String, unique=True, index=True)
    # Связь с платежами
    payments = relationship("PaymentDB", back_populates="user")
    # Связь с применением промокодов
    promo_code_usages = relationship("UserPromoCodeUsageDB", back_populates="user")

# Создание таблиц отключено по умолчанию, чтобы импорт приложения не требовал живую БД.
# Для локальной инициализации используйте `python init_db.py`.
if os.getenv("AUTO_CREATE_TABLES", "false").lower() == "true":
    Base.metadata.create_all(bind=engine)

# Модели API
class PromoCode(BaseModel):
    id: int
    code: str
    discount_percentage: Optional[float]  # Скидка в процентах
    days_free: Optional[int]  # Бесплатные дни
    min_subscription_months: int  # Минимальный срок подписки для использования
    is_active: bool  # Активен ли промокод
    usage_count: int  # Количество использований
    max_usage_count: int  # Максимальное количество использований

    class Config:
        from_attributes = True

class Server(BaseModel):
    country: str
    ip: str
    port: int
    load: float

class Tariff(BaseModel):
    key: str
    name: str
    devices: int
    price: float
    duration: int

class PaymentRequest(BaseModel):
    tariff_key: str
    user_id: int
    server_id: int
    promo_code: Optional[str] = None
    subscription_months: int

class User(BaseModel):
    username: str
    email: str
    vpn_key: Optional[str]

class CreateUserRequest(BaseModel):
    user_id: int
    email: str
    username: str
    password: str
    server_id: Optional[int] = None


def run_check_and_update_user_status():
    try:
        # Создаём новый цикл событий для этого потока
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        logging.info("Запуск асинхронной задачи проверки подписок...")  # Лог до вызова функции

        loop.run_until_complete(

        )  # Правильное использование await

        logging.info("Задача проверки подписок завершена.")  # Лог после выполнения функции
    except Exception as e:
        logging.error(f"Ошибка при выполнении задачи: {e}")


# Функция для запуска планировщика задач

def start_scheduler():
    scheduler = BackgroundScheduler(timezone=timezone("Europe/Moscow"))
    scheduler.add_job(
        run_check_and_update_user_status,
        trigger=IntervalTrigger(minutes=1),
        id="check_expired_subscriptions",
        name="Check expired subscriptions",
        replace_existing=True
    )
    scheduler.start()

@app.on_event("startup")
def on_startup():
    start_scheduler()
    logging.info("Планировщик задач успешно запущен.")


# Эндпоинт для ручного вызова проверки подписок
@app.post("/check-expired-subscriptions")
async def check_expired_subscriptions_endpoint(db: Session = Depends(get_db)):
    try:
        await check_expired_subscriptions.check_and_update_user_status(db)  # Используем await для асинхронной функции
        logging.info("Ручной вызов проверки подписок завершен.")
        return {"message": "Expired subscriptions check completed"}
    except Exception as e:
        logging.error(f"Ошибка при ручном вызове: {e}")
        return {"error": "Error occurred during expired subscriptions check."}

@app.get("/")
async def read_root():
    return {"message": "Welcome to the VPN API"}


@app.get("/tariffs", response_model=List[Tariff])
async def get_tariffs(db: Session = Depends(get_db)):
    tariffs = db.query(TariffDB).all()
    # Проверяем, что каждый тариф имеет id, name, и другие поля
    return tariffs

@app.post("/create-user", response_model=User)
async def create_user(data: CreateUserRequest, db: Session = Depends(get_db)):
    existing_user = db.query(UserDB).filter(UserDB.username == data.username).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already exists")

    # Создаем пользователя в БД
    new_user = UserDB(
        id=data.user_id,
        username=data.username,
        vpn_key=None,
        password=data.password,
        server_id=None,
        tariff_key=None,
        expires_at=None,
        device_limit=1,
        email=data.email
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return new_user

def update_shadowsocks_config(username: str, vpn_key: str):
    """ Локальное обновление Shadowsocks """
    try:
        with open(SHADOWSOCKS_CONFIG_PATH, "r") as f:
            config = json.load(f)

        if "servers" not in config:
            logging.error("Ошибка: В конфиге Shadowsocks отсутствует ключ 'servers'")
            return False

        # Получаем список занятых портов
        existing_ports = {server["server_port"] for server in config["servers"]}
        available_ports = set(range(8388, 8500)) - existing_ports
        if not available_ports:
            logging.error("Ошибка: Нет свободных портов для Shadowsocks")
            return False

        new_port = min(available_ports)

        new_server = {
            "address": "0.0.0.0",
            "server_port": new_port,
            "password": vpn_key,
            "method": "aes-256-gcm",
            "mode": "tcp_and_udp"
        }

        config["servers"].append(new_server)

        with open(SHADOWSOCKS_CONFIG_PATH, "w") as f:
            json.dump(config, f, indent=4)

        subprocess.run(["sudo", "systemctl", "restart", "shadowsocks-rust"], check=True)
        logging.info(f"Пользователь {username} добавлен в Shadowsocks (порт {new_port})")

        return True

    except Exception as e:
        logging.error(f"Ошибка при обновлении Shadowsocks локально: {e}")
        return False

def apply_promo_code(promo_code: str, tariff_price: float, subscription_months: int, user_id: int, db: Session):
    """ Проверяет промокод и применяет скидку или бесплатные дни """
    promo = db.query(PromoCodeDB).filter(PromoCodeDB.code == promo_code).first()

    if not promo:
        raise HTTPException(status_code=404, detail="Promo code not found")

    if not promo.is_active:
        raise HTTPException(status_code=400, detail="Promo code is not active")

    # Проверяем, подходит ли срок подписки для данного промокода
    if subscription_months < promo.min_subscription_months:
        raise HTTPException(status_code=400, detail="Promo code requires a longer subscription")

    # Проверяем, не превышен ли лимит использования
    if promo.usage_count >= promo.max_usage_count:
        raise HTTPException(status_code=400, detail="Promo code usage limit exceeded")

    # Проверяем, использовал ли пользователь уже этот промокод
    existing_usage = db.query(UserPromoCodeUsageDB).filter(
        UserPromoCodeUsageDB.user_id == user_id,
        UserPromoCodeUsageDB.promo_code_id == promo.id
    ).first()

    if existing_usage:
        raise HTTPException(status_code=400, detail="Promo code already used by this user")

    # Применяем скидку или бесплатные дни
    if promo.discount_percentage:
        discount = (tariff_price * promo.discount_percentage) / 100
        tariff_price -= discount
    elif promo.days_free:
        # Если тариф минимальный (например, 1 месяц), добавляем бесплатные дни
        if subscription_months == 1:
            free_days = promo.days_free
            # Устанавливаем дату окончания подписки с учетом бесплатных дней
            user = db.query(UserDB).filter(UserDB.id == user_id).first()
            if user:
                if user.expires_at:
                    user.expires_at += timedelta(days=free_days)  # Добавляем бесплатные дни к текущей дате
                else:
                    user.expires_at = datetime.now() + timedelta(days=free_days)  # Если дата истечения не задана, назначаем новые бесплатные дни

            db.commit()

    # Обновляем счетчик использования промокода
    promo.usage_count += 1
    db.commit()

    # Добавляем запись о применении промокода пользователем
    new_usage = UserPromoCodeUsageDB(user_id=user_id, promo_code_id=promo.id)
    db.add(new_usage)
    db.commit()

    return tariff_price  # Возвращаем обновленную цену после применения промокода

def update_shadowsocks_via_ssh(server_ip: str, user: str, username: str, vpn_key: str):
    """ Обновление Shadowsocks на удалённом сервере через SSH """
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        ssh.connect(hostname=server_ip, username=user, key_filename=os.path.expanduser(SSH_KEY_PATH))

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

        existing_ports = {server["server_port"] for server in config["servers"]}
        available_ports = set(range(8388, 8500)) - existing_ports
        if not available_ports:
            logging.error(f"Ошибка: Нет свободных портов на {server_ip}")
            return False

        new_port = min(available_ports)

        new_server = {
            "address": "0.0.0.0",
            "server_port": new_port,
            "password": vpn_key,
            "method": "aes-256-gcm",
            "mode": "tcp_and_udp"
        }

        config["servers"].append(new_server)

        new_config = json.dumps(config, indent=4)
        ssh.exec_command(f"echo '{new_config}' | sudo tee {SHADOWSOCKS_CONFIG_PATH}")

        ssh.exec_command("sudo systemctl restart shadowsocks-rust")

        logging.info(f"Пользователь {username} добавлен на сервер {server_ip} с портом {new_port}")

        return True

    except Exception as e:
        logging.error(f"Ошибка при добавлении пользователя {username} на {server_ip}: {e}")
        return False

    finally:
        ssh.close()


def add_user_to_shadowsocks(server_ip: str, user: str, username: str, vpn_key: str):
    """ Определяем, локальный ли это сервер и добавляем пользователя в Shadowsocks """
    try:
        local_ip = subprocess.getoutput("hostname -I | awk '{print $1}'").strip()

        if server_ip == local_ip:
            logging.info(f"Добавляем пользователя {username} локально на сервере {server_ip}")
            return update_shadowsocks_config(username, vpn_key)
        else:
            logging.info(f"Подключаемся к серверу {server_ip} через SSH...")
            return update_shadowsocks_via_ssh(server_ip, user, username, vpn_key)

    except Exception as e:
        logging.error(f"Ошибка при добавлении пользователя {username}: {e}")
        return False


@app.get("/user-info/{user_id}")
async def get_user_info(user_id: int, db: Session = Depends(get_db)):
    # Получаем пользователя
    user = db.query(UserDB).filter(UserDB.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Получаем последний успешный платеж
    payment = db.query(PaymentDB).filter(
        PaymentDB.user_id == user_id,
        PaymentDB.status == "success"
    ).order_by(PaymentDB.end_at.desc()).first()

    if not payment:
        raise HTTPException(status_code=404, detail="No active subscription found")

    # Получаем тариф
    tariff = db.query(TariffDB).filter(TariffDB.key == payment.tariff_key).first()
    if not tariff:
        raise HTTPException(status_code=404, detail="Tariff not found")

    # Получаем сервер
    server = db.query(ServerDB).filter(ServerDB.id == user.server_id).first()
    if not server:
        raise HTTPException(status_code=404, detail="Server not found")

    return {
        "id": user.id,
        "username": user.username,
        "vpn_key": user.vpn_key,
        "password": user.password,
        "server_id": user.server_id,
        "server_ip": server.ip,
        "tariff_key": user.tariff_key,
        "tariff_name": tariff.name,
        "expires_at": user.expires_at.strftime("%d.%m.%Y %H:%M"),
        "device_limit": user.device_limit,
        "status": user.status,
        "email": user.email
    }

@app.get("/payment-status")
async def get_payment_status(label: str, db: Session = Depends(get_db)):
    try:
        logging.info(f"Checking payment status for label: {label}")

        payment = db.query(PaymentDB).filter(PaymentDB.label == label).first()
        if not payment:
            logging.warning(f"Payment with label {label} not found in database")
            raise HTTPException(status_code=404, detail="Not Found")

        return {
            "label": payment.label,
            "status": payment.status,
            "tariff_key": payment.tariff_key,
            "amount": payment.amount,
            "created_at": str(payment.created_at) if payment.created_at else None  # Фикс
        }
    except Exception as e:
        logging.error(f"Error retrieving payment status: {e}")
        raise HTTPException(status_code=500, detail="Internal Server Error")

@app.post("/create-payment")
async def create_payment(data: PaymentRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    logging.info(f"Received payment request: {data}")

    # Проверяем, существует ли тариф
    tariff = db.query(TariffDB).filter(TariffDB.key == data.tariff_key).first()
    if not tariff:
        logging.warning(f"Tariff not found: {data.tariff_key}")
        raise HTTPException(status_code=404, detail="Tariff not found")

    # Применяем промокод (если есть)
    final_price = tariff.price
    extra_days = 0
    if data.promo_code:
        final_price = apply_promo_code(data.promo_code, tariff.price, data.subscription_months, data.user_id, db)
        promo = db.query(PromoCodeDB).filter(PromoCodeDB.code == data.promo_code).first()
        if promo and promo.days_free:
            extra_days = promo.days_free

    # Проверяем пользователя
    user = db.query(UserDB).filter(UserDB.id == data.user_id).first()
    if not user:
        logging.warning(f"User {data.user_id} not found.")
        raise HTTPException(status_code=404, detail="User not found")

    # Проверка сервера
    server = SERVERS.get(data.server_id)
    if not server:
        logging.warning(f"Server ID {data.server_id} not found")
        raise HTTPException(status_code=404, detail="Server not found")

    # Генерируем label
    label = str(uuid.uuid4())

    # Время действия тарифа
    start_at = func.now()
    end_at = func.now() + timedelta(days=tariff.duration + extra_days)

    # Создание платежа в БД
    new_payment = PaymentDB(
        user_id=data.user_id,
        label=label,
        tariff_key=tariff.key,
        amount=final_price,
        status="pending",
        created_at=func.now(),
        server_id=data.server_id,
        start_at=start_at,
        end_at=end_at
    )
    db.add(new_payment)
    db.commit()
    db.refresh(new_payment)
    logging.info(f"Payment {label} successfully created in database.")

    # Ручная генерация ссылки оплаты YooMoney
    payment_url = (
        f"https://yoomoney.ru/quickpay/confirm.xml?"
        f"receiver={RECEIVER}"
        f"&quickpay-form=shop"
        f"&targets={tariff.name}"
        f"&sum={final_price}"
        f"&label={label}"
        f"&successURL={PAYMENT_SUCCESS_URL}"
    )

    return {
        "payment_url": payment_url,
        "tariff_name": tariff.name,
        "price": final_price,
        "label": label
    }

@app.post("/payment-success")
async def payment_success(payment_info: PaymentRequest, db: Session = Depends(get_db)):
    logging.info(f"Processing payment for label {payment_info.label}")

    # Получаем платеж по метке
    payment = db.query(PaymentDB).filter(PaymentDB.label == payment_info.label).first()
    if not payment or payment.status != "pending":
        raise HTTPException(status_code=400, detail="Invalid or already processed payment")

    # Получаем пользователя
    user = db.query(UserDB).filter(UserDB.id == payment.user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # Получаем тариф
    tariff = db.query(TariffDB).filter(TariffDB.key == payment.tariff_key).first()
    if not tariff:
        raise HTTPException(status_code=404, detail="Tariff not found")

    # Проверка промокода (если есть)
    extra_days = 0
    if payment.promo_code:
        promo = db.query(PromoCodeDB).filter(PromoCodeDB.code == payment.promo_code).first()
        if promo and promo.days_free:
            extra_days = promo.days_free

    total_days = tariff.duration + extra_days

    # Генерация vpn_key
    vpn_key = secrets.token_hex(16)

    # Обновляем данные пользователя
    user.status = "active"
    user.vpn_key = vpn_key
    user.expires_at = datetime.now() + timedelta(days=total_days)
    user.server_id = payment.server_id
    user.tariff_key = payment.tariff_key

    # Обновляем данные платежа
    payment.status = "success"
    payment.start_at = datetime.now()
    payment.end_at = datetime.now() + timedelta(days=total_days)

    db.commit()

    return {
        "message": "Payment successful, user activated",
        "vpn_key": vpn_key,
        "expires_at": user.expires_at
    }

@app.get("/servers")
async def get_servers(db: Session = Depends(get_db)):
    # Получаем все серверы из базы данных
    servers = db.query(ServerDB).all()
    return servers

@app.post("/webhook")
async def webhook(request: Request, db: Session = Depends(get_db)):
    try:
        form_data = await request.form()
        logging.info(f"Получен вебхук: {dict(form_data)}")

        required_fields = ["notification_type", "operation_id", "amount", "currency",
                           "datetime", "codepro", "label", "sha1_hash"]
        missing_fields = [field for field in required_fields if field not in form_data or not form_data[field].strip()]
        if missing_fields:
            return JSONResponse(status_code=400, content={"status": "failed", "message": f"Missing fields: {', '.join(missing_fields)}"})

        sender_value = form_data.get("sender", "").strip()
        check_string = "&".join([
            form_data["notification_type"],
            form_data["operation_id"],
            form_data["amount"],
            form_data["currency"],
            form_data["datetime"],
            sender_value,
            form_data["codepro"],
            SECRET_KEY,
            form_data["label"]
        ])
        expected_hash = hashlib.sha1(check_string.encode()).hexdigest()
        received_hash = form_data["sha1_hash"]

        if expected_hash != received_hash:
            return JSONResponse(status_code=400, content={"status": "failed", "message": "Invalid hash"})

        label = form_data.get("label", "").strip()
        if not label:
            return JSONResponse(status_code=200, content={"status": "success", "message": "No label provided"})

        payment = db.query(PaymentDB).filter(PaymentDB.label == label).first()
        if not payment:
            return JSONResponse(status_code=404, content={"status": "failed", "message": "Payment not found"})
        if payment.status == "success":
            return JSONResponse(status_code=200, content={"status": "success", "message": "Payment already processed"})

        # Получаем тариф
        tariff = db.query(TariffDB).filter(TariffDB.key == payment.tariff_key).first()
        if not tariff:
            return JSONResponse(status_code=404, content={"status": "failed", "message": "Tariff not found"})

        extra_days = 0
        promo_usage = db.query(UserPromoCodeUsageDB).filter(UserPromoCodeUsageDB.user_id == payment.user_id).first()
        if promo_usage:
            promo = db.query(PromoCodeDB).filter(PromoCodeDB.id == promo_usage.promo_code_id).first()
            if promo and promo.days_free:
                extra_days = promo.days_free
        total_days = tariff.duration + extra_days

        # Обновляем статус платежа
        payment.status = "success"
        payment.start_at = datetime.now()
        payment.end_at = payment.start_at + timedelta(days=total_days)  # Используем total_days
        db.commit()

        # Обработка пользователя
        user = db.query(UserDB).filter(UserDB.id == payment.user_id).first()
        vpn_key = secrets.token_hex(16)
        if not user:
            user = UserDB(
                id=payment.user_id,
                username=f"user_{payment.user_id}",
                vpn_key=vpn_key,
                password=secrets.token_urlsafe(12),
                server_id=payment.server_id,
                tariff_key=payment.tariff_key,
                email=f"user{payment.user_id}@vpn.com",
                status="active",
                expires_at=payment.end_at,
                device_limit=1
            )
            db.add(user)
            db.commit()
            db.refresh(user)
        else:
            if not user.vpn_key:
                user.vpn_key = vpn_key
            user.status = "active"
            user.expires_at = payment.end_at
            user.server_id = payment.server_id
            user.tariff_key = payment.tariff_key
            db.commit()

        # Добавляем в Shadowsocks
        server = SERVERS.get(user.server_id)
        if server:
            added = add_user_to_shadowsocks(server["ip"], server["user"], user.username, user.vpn_key)
            if not added:
                logging.error(f"Ошибка при добавлении {user.username} в Shadowsocks.")
        else:
            logging.warning(f"Сервер с ID {user.server_id} не найден")

        logging.info(f"Платёж {label} успешно обработан.")
        return JSONResponse(status_code=200, content={"status": "success", "message": "Payment processed"})

    except Exception as e:
        logging.error(f"Ошибка при обработке вебхука: {e}", exc_info=True)
        db.rollback()
        return JSONResponse(status_code=500, content={"status": "error", "message": "Internal Server Error"})

@app.get("/check-user/{user_id}")
async def check_user(user_id: int, db: Session = Depends(get_db)):
    # Проверка, есть ли пользователь с таким user_id в базе данных
    user = db.query(UserDB).filter(UserDB.id == user_id).first()

    if user:
        return {"status": "User already registered", "user_id": user_id}
    else:
        raise HTTPException(status_code=404, detail="User not found")
