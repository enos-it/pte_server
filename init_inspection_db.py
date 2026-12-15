from pathlib import Path

from sqlalchemy import func, select

from app import load_database_config
from model import Base, Inspection, InspectionItem, InspectionPoint, get_engine

INSPECTION_TABLES = (InspectionPoint.__table__, Inspection.__table__, InspectionItem.__table__)
REFERENCE_FILE = Path(__file__).with_name("inspection_points.sql")


def seed_inspection_points(connection):
    sql = REFERENCE_FILE.read_text(encoding="utf-8")
    if not sql.strip():
        raise RuntimeError(f"{REFERENCE_FILE.name} is empty")
    if connection.execute(select(func.count()).select_from(InspectionPoint)).scalar():
        return False
    connection.exec_driver_sql(sql)
    return True


def initialize_inspection_tables(engine):
    with engine.begin() as connection:
        Base.metadata.create_all(connection, tables=INSPECTION_TABLES)
        return seed_inspection_points(connection)


if __name__ == "__main__":
    engine = get_engine(*load_database_config())
    if initialize_inspection_tables(engine):
        print("Inspection tables created and inspection points populated.")
    else:
        print("Inspection tables are present; existing inspection points were left unchanged.")
