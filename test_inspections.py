import unittest
from copy import deepcopy
from unittest.mock import patch

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.dialects import mysql
from sqlalchemy.dialects.mysql import DOUBLE
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateTable

import app as server
from init_db import initialize_database
from init_inspection_db import initialize_inspection_tables
from model import Inspection, InspectionItem, InspectionPoint


@compiles(DOUBLE, "sqlite")
def compile_mysql_double_for_sqlite(_type, _compiler, **_kwargs):
    return "FLOAT"


class InspectionModelTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        self.addCleanup(self.engine.dispose)
        self.assertTrue(initialize_inspection_tables(self.engine))
        self.inspection = {
            "OID": "7b2e0000-0000-4000-8000-000000000001",
            "performedBy": "Janez",
            "startedMs": 1000,
            "finishedMs": 2000,
            "okCount": 0,
            "failCount": 1,
            "status": "FINISHED",
            "updatedBy": None,
            "updatedMs": 2000,
            "sentBy": "Janez",
        }
        self.item = {
            "inspectionOID": self.inspection["OID"],
            "pointId": "ko_pepel",
            "pointText": "Besedilo ob pregledu",
            "ok": False,
            "comment": "Preveriti",
            "answeredMs": 1500,
        }

    def test_seed_contains_all_points_and_preserves_existing_data(self):
        with self.engine.begin() as connection:
            points = connection.execute(
                select(InspectionPoint).order_by(InspectionPoint.sortOrder)
            ).all()
            self.assertEqual(len(points), 27)
            self.assertEqual([row.sortOrder for row in points], list(range(1, 28)))
            self.assertEqual(points[0].id, "ks_shema")
            self.assertEqual(points[-1].id, "ko_susilec")
            self.assertEqual(points[5].component, "Hidravlika štokerja")
            self.assertIn("razgrni; je potrebno", points[22].text)
            self.assertTrue(all(row.active for row in points))
            connection.execute(
                InspectionPoint.__table__.update().where(InspectionPoint.id == "ks_shema").values(active=False)
            )
        self.assertFalse(initialize_inspection_tables(self.engine))
        with self.engine.connect() as connection:
            self.assertFalse(connection.execute(
                select(InspectionPoint.active).where(InspectionPoint.id == "ks_shema")
            ).scalar())

    def test_constraints_and_historical_point_text(self):
        with self.engine.begin() as connection:
            connection.execute(Inspection.__table__.insert().values(**self.inspection))
            connection.execute(InspectionItem.__table__.insert().values(**self.item))
            connection.execute(
                InspectionPoint.__table__.update().where(InspectionPoint.id == "ko_pepel")
                .values(text="Novo besedilo")
            )
        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(select(InspectionItem.pointText)).scalar(), "Besedilo ob pregledu")
        for table, values in (
            (Inspection, self.inspection),
            (InspectionItem, self.item),
            (InspectionItem, dict(self.item, pointId="unknown")),
            (InspectionItem, dict(self.item, inspectionOID="00000000-0000-4000-8000-000000000000")),
            (InspectionItem, dict(self.item, pointId="ks_ups", ok=True, comment="Ni dovoljeno")),
            (Inspection, dict(self.inspection, OID="7b2e0000-0000-4000-8000-000000000002", status="DRAFT")),
        ):
            with self.subTest(table=table.__tablename__, values=values):
                with self.assertRaises(IntegrityError):
                    with self.engine.begin() as connection:
                        connection.execute(table.__table__.insert().values(**values))

    def test_mysql_schema_contains_requested_keys_and_types(self):
        dialect = mysql.dialect()
        point_ddl = str(CreateTable(InspectionPoint.__table__).compile(dialect=dialect))
        inspection_ddl = str(CreateTable(Inspection.__table__).compile(dialect=dialect))
        item_ddl = str(CreateTable(InspectionItem.__table__).compile(dialect=dialect))
        self.assertIn("id VARCHAR(30) NOT NULL", point_ddl)
        self.assertIn("`OID` CHAR(36) NOT NULL", inspection_ddl)
        self.assertIn("FOREIGN KEY(`inspectionOID`) REFERENCES inspections (`OID`)", item_ddl)
        self.assertIn("FOREIGN KEY(`pointId`) REFERENCES inspection_points (id)", item_ddl)
        self.assertIn("UNIQUE (`inspectionOID`, `pointId`)", item_ddl)

    def test_fresh_database_initialization_loads_points(self):
        engine = create_engine("sqlite://")
        try:
            initialize_database(engine)
            with engine.connect() as connection:
                self.assertEqual(connection.execute(select(func.count()).select_from(InspectionPoint)).scalar(), 27)
        finally:
            engine.dispose()

    def test_initialization_preserves_other_tables(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE existing_data (value INTEGER NOT NULL)")
                connection.exec_driver_sql("INSERT INTO existing_data (value) VALUES (42)")
            self.assertTrue(initialize_inspection_tables(engine))
            with engine.connect() as connection:
                self.assertEqual(connection.exec_driver_sql("SELECT value FROM existing_data").scalar(), 42)
        finally:
            engine.dispose()


class InspectionApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        initialize_inspection_tables(self.engine)
        self.addCleanup(self.engine.dispose)
        self.Session = sessionmaker(bind=self.engine)
        session_patch = patch.object(server, "get_session", side_effect=lambda *args: self.Session())
        session_patch.start()
        self.addCleanup(session_patch.stop)
        config_patch = patch.object(server, "load_database_config", return_value=("host", "user", "password", "db"))
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.client = server.app.test_client()
        with self.Session() as session:
            points = session.query(InspectionPoint).order_by(InspectionPoint.sortOrder).all()
            items = [
                {"pointId": point.id, "pointText": point.text, "ok": index != 0,
                 "comment": "Preveriti" if index == 0 else None, "answeredMs": 1500}
                for index, point in enumerate(points)
            ]
        self.inspection = {
            "id": "7b2e0000-0000-4000-8000-000000000001",
            "performedBy": "Janez", "startedMs": 1000, "finishedMs": 2000,
            "okCount": 26, "failCount": 1, "status": "FINISHED",
            "updatedBy": None, "updatedMs": 2000, "sentBy": "Janez",
            "deletedBy": None, "deletedMs": None, "items": items,
        }

    def test_create_repeat_update_and_soft_delete(self):
        response = self.client.post("/api/inspections", json=[self.inspection])
        self.assertEqual((response.status_code, response.json), (200, {"count": 1, "created": 1, "updated": 0}))
        response = self.client.post("/api/inspections", json=[self.inspection])
        self.assertEqual((response.status_code, response.json), (200, {"count": 1, "created": 0, "updated": 1}))
        with self.Session.begin() as session:
            session.add(InspectionPoint(id="stara_tocka", area="SILOS", text="Stara",
                                        sortOrder=28, active=False))
        updated = deepcopy(self.inspection)
        updated.update(status="DELETED", deletedBy="Admin", deletedMs=3000, updatedMs=3000)
        updated["items"][0]["pointText"] = "Prejšnje besedilo"
        updated["items"][0]["comment"] = "Popravljeno"
        removed_id = updated["items"][1]["pointId"]
        updated["items"][1]["pointId"] = "stara_tocka"
        response = self.client.post("/api/inspections", json=[updated])
        self.assertEqual(response.status_code, 200)
        with self.Session() as session:
            row = session.query(Inspection).one()
            answers = session.query(InspectionItem).filter_by(inspectionOID=row.OID).all()
            self.assertEqual((row.status, row.deletedBy, row.deletedMs), ("DELETED", "Admin", 3000))
            self.assertEqual(len(answers), 27)
            self.assertNotIn(removed_id, {answer.pointId for answer in answers})
            self.assertIn("stara_tocka", {answer.pointId for answer in answers})
            changed = next(answer for answer in answers if answer.pointId == updated["items"][0]["pointId"])
            self.assertEqual((changed.pointText, changed.comment), ("Prejšnje besedilo", "Popravljeno"))

    def test_accepts_android_empty_comments_for_ok_answers(self):
        first = deepcopy(self.inspection)
        first.update(okCount=27, failCount=0, deletedBy="", deletedMs=0, updatedBy="")
        for item in first["items"]:
            item.update(ok=True, comment="")
        second = deepcopy(first)
        second["id"] = "7b2e0000-0000-4000-8000-000000000002"
        second.update(okCount=26, failCount=1)
        second["items"][0].update(ok=False, comment="Preveriti")

        response = self.client.post("/api/inspections", json=[first, second])
        self.assertEqual((response.status_code, response.json), (200, {"count": 2, "created": 2, "updated": 0}))
        with self.Session() as session:
            answers = session.query(InspectionItem).all()
            self.assertEqual(len(answers), 54)
            self.assertTrue(all(answer.comment is None for answer in answers if answer.ok))
            self.assertEqual(next(answer.comment for answer in answers if not answer.ok), "Preveriti")

    def test_lists_inspections_with_items_and_filters(self):
        second = deepcopy(self.inspection)
        second.update(id="7b2e0000-0000-4000-8000-000000000002", performedBy="Marija",
                      okCount=27, failCount=0, finishedMs=3000)
        for item in second["items"]:
            item.update(ok=True, comment=None)
        self.assertEqual(self.client.post("/api/inspections", json=[self.inspection, second]).status_code, 200)

        data = self.client.get("/api/inspections").json
        self.assertEqual([row["performedBy"] for row in data["inspections"]], ["Marija", "Janez"])
        self.assertFalse(data["hasNext"])
        janez = data["inspections"][1]
        self.assertEqual(len(janez["items"]), 27)
        self.assertEqual((janez["items"][0]["pointId"], janez["items"][0]["area"], janez["items"][0]["ok"],
                          janez["items"][0]["comment"]), ("ks_shema", "KONTROLNA SOBA", False, "Preveriti"))
        self.assertEqual(janez["items"][5]["component"], "Hidravlika štokerja")
        for query, expected in (("failed=1", ["Janez"]), ("performedBy=mari", ["Marija"]),
                                ("status=DELETED", [])):
            with self.subTest(query=query):
                rows = self.client.get(f"/api/inspections?{query}").json["inspections"]
                self.assertEqual([row["performedBy"] for row in rows], expected)
        for query in ("page=x", "status=DRAFT"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/inspections?{query}").status_code, 400)

    def test_rejects_invalid_batches_without_changing_existing_inspection(self):
        for body in ([], {}, None):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/inspections", json=body).status_code, 400)
        self.assertEqual(self.client.post("/api/inspections", json=[self.inspection]).status_code, 200)
        modified = deepcopy(self.inspection)
        modified["performedBy"] = "Spremenjen"
        bad_cases = []
        bad = deepcopy(self.inspection)
        bad["id"] = "not-a-uuid"
        bad_cases.append((bad, "UUID"))
        bad = deepcopy(self.inspection)
        bad["items"].pop()
        bad_cases.append((bad, "27"))
        bad = deepcopy(self.inspection)
        bad["items"][1]["pointId"] = bad["items"][0]["pointId"]
        bad_cases.append((bad, "duplicate"))
        bad = deepcopy(self.inspection)
        bad["items"][1]["pointId"] = "neznana"
        bad_cases.append((bad, "Unknown pointId"))
        bad = deepcopy(self.inspection)
        bad["items"][1]["ok"] = 1
        bad_cases.append((bad, "boolean"))
        bad = deepcopy(self.inspection)
        bad["items"][1]["comment"] = "Besedilo"
        bad_cases.append((bad, "comment"))
        bad = deepcopy(self.inspection)
        bad["okCount"] = 25
        bad_cases.append((bad, "okCount"))
        bad = deepcopy(self.inspection)
        bad["finishedMs"] = True
        bad_cases.append((bad, "finishedMs"))
        for bad, message in bad_cases:
            with self.subTest(message=message):
                bad["id"] = "7b2e0000-0000-4000-8000-000000000002" if message != "UUID" else bad["id"]
                response = self.client.post("/api/inspections", json=[modified, bad])
                self.assertEqual(response.status_code, 400)
                self.assertIn(message, response.json["error"])
        self.assertEqual(self.client.post("/api/inspections", json=[modified, self.inspection]).status_code, 400)
        with self.Session() as session:
            self.assertEqual(session.query(Inspection).count(), 1)
            self.assertEqual(session.query(Inspection).one().performedBy, "Janez")
            self.assertEqual(session.query(InspectionItem).count(), 27)

    def test_database_error_rolls_back_whole_batch(self):
        self.assertEqual(self.client.post("/api/inspections", json=[self.inspection]).status_code, 200)
        changed = deepcopy(self.inspection)
        changed["performedBy"] = "Spremenjen"
        changed["items"][0]["comment"] = "Spremenjen komentar"
        second = deepcopy(self.inspection)
        second["id"] = "7b2e0000-0000-4000-8000-000000000002"

        def reject_second(_mapper, _connection, target):
            if target.OID == second["id"]:
                raise IntegrityError("insert", {}, ValueError("test failure"))

        event.listen(Inspection, "before_insert", reject_second)
        try:
            response = self.client.post("/api/inspections", json=[changed, second])
        finally:
            event.remove(Inspection, "before_insert", reject_second)
        self.assertEqual(response.status_code, 400)
        with self.Session() as session:
            self.assertEqual(session.query(Inspection).one().performedBy, "Janez")
            self.assertEqual(session.query(InspectionItem).count(), 27)
            self.assertEqual(session.query(InspectionItem).filter_by(pointId="ks_shema").one().comment, "Preveriti")

    def test_saves_multiple_inspections(self):
        second = deepcopy(self.inspection)
        second["id"] = "7b2e0000-0000-4000-8000-000000000002"
        response = self.client.post("/api/inspections", json=[self.inspection, second])
        self.assertEqual((response.status_code, response.json), (200, {"count": 2, "created": 2, "updated": 0}))
        with self.Session() as session:
            self.assertEqual(session.query(Inspection).count(), 2)
            self.assertEqual(session.query(InspectionItem).count(), 54)


if __name__ == "__main__":
    unittest.main()
