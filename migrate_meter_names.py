from sqlalchemy import inspect, text

from app import load_database_config
from init_meters_db import ensure_meter_names
from model import get_engine


def backfill_meter_names(connection):
    meters = connection.execute(
        text("SELECT id, name FROM meters WHERE meterNameId IS NULL ORDER BY id")
    ).all()
    names = ensure_meter_names(connection, (name for _, name in meters))
    for meter_id, name in meters:
        connection.execute(
            text("UPDATE meters SET meterNameId = :name_id WHERE id = :id AND meterNameId IS NULL"),
            {"name_id": names[name], "id": meter_id},
        )

    invalid = connection.execute(text(
        "SELECT COUNT(*) FROM meters LEFT JOIN meter_names ON meters.meterNameId = meter_names.id "
        "WHERE meters.meterNameId IS NULL OR meter_names.id IS NULL"
    )).scalar()
    if invalid:
        raise RuntimeError(f"{invalid} meters have missing or invalid meterNameId values")


def migrate_meter_names(engine):
    if engine.dialect.name != "mysql":
        raise RuntimeError("This migration supports MySQL only")
    inspector = inspect(engine)
    if not inspector.has_table("meters") or not inspector.has_table("meter_names"):
        raise RuntimeError("Both meters and meter_names tables must exist")

    columns = {column["name"]: column for column in inspector.get_columns("meters")}
    if "meterNameId" not in columns:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE meters ADD COLUMN meterNameId INTEGER NULL")

    with engine.begin() as connection:
        backfill_meter_names(connection)

    inspector = inspect(engine)
    column = next(column for column in inspector.get_columns("meters") if column["name"] == "meterNameId")
    foreign_keys = [
        key for key in inspector.get_foreign_keys("meters")
        if key["constrained_columns"] == ["meterNameId"]
    ]
    if any(key["referred_table"] != "meter_names" or key["referred_columns"] != ["id"]
           for key in foreign_keys):
        raise RuntimeError("meters.meterNameId has an unexpected foreign key")
    if column["nullable"]:
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE meters MODIFY COLUMN meterNameId INTEGER NOT NULL")
    if not foreign_keys:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "ALTER TABLE meters ADD CONSTRAINT fk_meters_meter_name "
                "FOREIGN KEY (meterNameId) REFERENCES meter_names (id)"
            )


if __name__ == "__main__":
    engine = get_engine(*load_database_config())
    migrate_meter_names(engine)
    print("Meter name references updated.")
