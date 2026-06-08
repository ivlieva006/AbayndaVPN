import os

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

load_dotenv()

# Настройка строки подключения к базе данных
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://vpn_user:change-me@localhost/vpn_db")

engine = create_engine(
    DATABASE_URL,
    pool_size=30,
    max_overflow=50,
    pool_timeout=30,
    pool_pre_ping=True
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Функция получения сессии
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
