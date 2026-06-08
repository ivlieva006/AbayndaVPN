from sqlalchemy import create_engine
from main import Base  # обязательно есть в main.py
from db import DATABASE_URL  # строка подключения из твоего db.py

engine = create_engine(DATABASE_URL)
Base.metadata.create_all(engine)

print("✅ Таблицы успешно созданы.")
