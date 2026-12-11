import unittest

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.dialects.mysql import DOUBLE
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles

from init_db import initialize_database
from init_meters_db import initialize_meters
from migrate_meter_names import backfill_meter_names, migrate_meter_names
from model import Meter, MeterName, Site, SubGroup, Unit


@compiles(DOUBLE, "sqlite")
def compile_mysql_double_for_sqlite(_type, _compiler, **_kwargs):
    return "FLOAT"


class MeterInitializationTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        initialize_database(self.engine)
        self.addCleanup(self.engine.dispose)

    def test_seed_contains_meter_details_and_references(self):
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(select(func.count()).select_from(Meter)).scalar(), 102)
            rows = connection.execute(
                select(Meter.code, Meter.reportCode, Site.name, SubGroup.name, Unit.name,
                       Meter.name, Meter.decimals, Meter.cumulative)
                .join(Site, Meter.siteId == Site.id)
                .join(SubGroup, Meter.subGroupId == SubGroup.id)
                .join(Unit, Meter.unitId == Unit.id)
                .where(Meter.code.in_(["bela_bosch_zagoni", "pretok_vodarna"]))
            ).all()
        self.assertEqual(set(rows), {
            ("bela_bosch_zagoni", "ST-039", "Bela", "Bosch", "", "Števec zagonov", 0, True),
            ("pretok_vodarna", None, "Jesenice", "", "m³/h", "Pretok", 1, None),
        })

    def test_existing_database_resolves_reference_ids_and_refuses_overwrite(self):
        with self.engine.begin() as connection:
            connection.execute(Meter.__table__.delete())
            connection.execute(Site.__table__.update().where(Site.name == "Bela").values(id=51))
        initialize_meters(self.engine)
        with self.engine.connect() as connection:
            self.assertEqual(
                connection.execute(select(Meter.siteId).where(Meter.code == "bela_bosch_zagoni")).scalar(),
                51,
            )
        with self.assertRaisesRegex(RuntimeError, "not empty"):
            initialize_meters(self.engine)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(select(func.count()).select_from(Meter)).scalar(), 102)

    def test_missing_reference_does_not_partially_seed(self):
        with self.engine.begin() as connection:
            connection.execute(Meter.__table__.delete())
            connection.execute(Unit.__table__.delete().where(Unit.name == "Nm³"))
        with self.assertRaises(IntegrityError):
            initialize_meters(self.engine)
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(select(func.count()).select_from(Meter)).scalar(), 0)

    def test_seed_name_links_are_exact_and_required(self):
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(Meter.name, MeterName.name)
                .join(MeterName, Meter.meterNameId == MeterName.id)
            ).all()
        self.assertEqual(len(rows), 102)
        self.assertTrue(all(meter_name == reference_name for meter_name, reference_name in rows))
        with self.engine.begin() as connection:
            with self.assertRaises(IntegrityError):
                connection.execute(Meter.__table__.update().values(meterNameId=None))


class MeterNameMigrationTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as connection:
            MeterName.__table__.create(connection)
            connection.exec_driver_sql(
                "CREATE TABLE meters (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL, meterNameId INTEGER)"
            )
            connection.execute(MeterName.__table__.insert(), [
                {"id": 1, "name": "Števec Ur"}, {"id": 2, "name": "Števec ur"},
                {"id": 3, "name": "Števec ur"},
            ])
            connection.exec_driver_sql(
                "INSERT INTO meters (id, name, meterNameId) VALUES "
                "(1, 'Števec ur', NULL), (2, 'Lambda sonda', NULL), (3, 'Števec ur', 1)"
            )

    def test_backfill_preserves_existing_links_and_reuses_exact_names(self):
        with self.engine.begin() as connection:
            backfill_meter_names(connection)
            backfill_meter_names(connection)
            rows = connection.exec_driver_sql("SELECT id, meterNameId FROM meters ORDER BY id").all()
            names = connection.execute(select(MeterName.id, MeterName.name).order_by(MeterName.id)).all()
        self.assertEqual(rows, [(1, 2), (2, 4), (3, 1)])
        self.assertEqual(names[-1], (4, "Lambda sonda"))
        self.assertEqual(len(names), 4)

    def test_backfill_rejects_invalid_existing_link(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("UPDATE meters SET meterNameId = 999 WHERE id = 3")
        with self.assertRaisesRegex(RuntimeError, "invalid meterNameId"):
            with self.engine.begin() as connection:
                backfill_meter_names(connection)
        with self.engine.connect() as connection:
            self.assertEqual(
                connection.exec_driver_sql("SELECT COUNT(*) FROM meters WHERE meterNameId IS NULL").scalar(), 2
            )

    def test_migration_rejects_unsupported_database(self):
        with self.assertRaisesRegex(RuntimeError, "MySQL only"):
            migrate_meter_names(self.engine)


if __name__ == "__main__":
    unittest.main()
