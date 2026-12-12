import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

RAW_DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./kovapay.db")

# Render PostgreSQL injects "postgres://", which SQLAlchemy 2.0 requires as "postgresql://".
if RAW_DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = RAW_DATABASE_URL.replace("postgres://", "postgresql://", 1)
else:
    DATABASE_URL = RAW_DATABASE_URL

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    echo=False,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
