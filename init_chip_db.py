from pathlib import Path

from sqlalchemy import func, select

from app import load_database_config
from model import Base, ChipDelivery, ChipSupplier, ChipWeighing, get_engine

CHIP_TABLES = (ChipSupplier.__table__, ChipDelivery.__table__, ChipWeighing.__table__)
REFERENCE_FILE = Path(__file__).with_name("static") / "reference_data_chip.sql"


def initialize_chip_tables(engine):
    """Create missing chip delivery tables and seed an empty chip_suppliers table.

    Existing tables and their data are left untouched. Returns True if suppliers were seeded.
    """
    sql = REFERENCE_FILE.read_text(encoding="utf-8-sig")
    if not sql.strip():
        raise RuntimeError(f"{REFERENCE_FILE.name} is empty")

    with engine.begin() as connection:
        Base.metadata.create_all(connection, tables=CHIP_TABLES)
        if connection.execute(select(func.count()).select_from(ChipSupplier)).scalar():
            return False
        for statement in sql.split(";"):
            if statement.strip():
                connection.exec_driver_sql(statement)
        return True


if __name__ == "__main__":
    engine = get_engine(*load_database_config())
    if initialize_chip_tables(engine):
        print("Chip delivery tables created and chip_suppliers populated.")
    else:
        print("Chip delivery tables are present; chip_suppliers already contains data and was left unchanged.")
