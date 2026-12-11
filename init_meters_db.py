from pathlib import Path

from sqlalchemy import func, select

from app import load_database_config
from model import Meter, MeterName, get_engine

REFERENCE_FILE = Path(__file__).with_name("meters_data.sql")
METER_NAMES_FILE = Path(__file__).with_name("meter_names_data.sql")


def ensure_meter_names(connection, names):
    existing = {}
    for row in connection.execute(select(MeterName.id, MeterName.name).order_by(MeterName.id)):
        existing.setdefault(row.name, row.id)
    for name in names:
        if name not in existing:
            result = connection.execute(MeterName.__table__.insert().values(name=name))
            existing[name] = result.inserted_primary_key[0]
    return existing


def seed_meters(connection):
    sql = REFERENCE_FILE.read_text(encoding="utf-8")
    if not sql.strip():
        raise RuntimeError(f"{REFERENCE_FILE.name} is empty")
    if connection.execute(select(func.count()).select_from(Meter)).scalar():
        raise RuntimeError("The meters table is not empty; existing data was not changed")
    names_sql = METER_NAMES_FILE.read_text(encoding="utf-8")
    if not names_sql.strip():
        raise RuntimeError(f"{METER_NAMES_FILE.name} is empty")
    names = connection.exec_driver_sql(names_sql).scalars().all()
    if not names:
        raise RuntimeError(f"{METER_NAMES_FILE.name} contains no names")
    ensure_meter_names(connection, names)
    for statement in sql.split(";"):
        if statement.strip():
            connection.exec_driver_sql(statement)


def initialize_meters(engine):
    with engine.begin() as connection:
        Meter.__table__.create(connection, checkfirst=True)
        seed_meters(connection)


if __name__ == "__main__":
    engine = get_engine(*load_database_config())
    initialize_meters(engine)
    print("Meter table created and populated.")
