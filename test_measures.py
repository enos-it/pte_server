import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openpyxl import load_workbook
from sqlalchemy import create_engine, event, func, inspect, select
from sqlalchemy.dialects.mysql import DOUBLE
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

import app as server
from init_db import initialize_database
from model import Base, Group, Measures, MeterName, Site, SubGroup, Unit


@compiles(DOUBLE, "sqlite")
def compile_mysql_double_for_sqlite(_type, _compiler, **_kwargs):
    return "FLOAT"


class DatabaseConfigTest(unittest.TestCase):
    def test_reads_database_config_with_special_characters(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "param.ini"
            path.write_text(
                "[database]\ndb_host = db.local\ndb_user = reader\ndb_password = p%#=word\ndb_name = measures\n",
                encoding="utf-8",
            )
            self.assertEqual(
                server.load_database_config(path), ("db.local", "reader", "p%#=word", "measures")
            )

    def test_missing_and_invalid_configuration(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "param.ini"
            with self.assertRaisesRegex(server.DatabaseConfigurationError, "read or parse"):
                server.load_database_config(path)
            for content, message in (
                ("not an ini file", "read or parse"),
                ("[other]\ndb_host = host\n", r"\[database\]"),
                ("[database]\ndb_host = host\ndb_user = user\ndb_password = \ndb_name = db\n", "db_password"),
            ):
                with self.subTest(content=content):
                    path.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(server.DatabaseConfigurationError, message):
                        server.load_database_config(path)


class MeasuresTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")

        @event.listens_for(self.engine, "connect")
        def enable_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")

        initialize_database(self.engine)
        self.Session = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.session_patch = patch.object(server, "get_session", side_effect=lambda *args: self.Session())
        self.session_patch.start()
        self.addCleanup(self.session_patch.stop)
        config_patch = patch.object(server, "load_database_config", return_value=("host", "user", "password", "db"))
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.addCleanup(self.engine.dispose)
        self.client = server.app.test_client()
        self.measure = {
            "id": "oid-1",
            "siteId": 1,
            "groupId": 1,
            "subGroupId": 1,
            "unitId": 1,
            "meterNameId": 1,
            "value": 12.5,
            "timestampMs": 123,
            "enteredBy": "user",
        }

    def test_database_configuration_error_is_reported(self):
        with patch.object(server, "load_database_config", side_effect=server.DatabaseConfigurationError("invalid config")):
            for path in ("/api/measures", "/api/measure-filters", "/api/export/measures", "/api/measures/user"):
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 503)
                    self.assertIn("param.ini", response.json["error"])
            response = self.client.post("/api/measures", json=[self.measure])
            self.assertEqual(response.status_code, 503)

    def test_create_and_read_measure(self):
        response = self.client.post("/api/measures", json=[self.measure])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["count"], 1)
        response = self.client.get("/api/measures/user")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json), 1)
        result = response.json[0]
        self.assertEqual(float(result.pop("value")), self.measure["value"])
        self.assertEqual(result, {key: value for key, value in self.measure.items() if key != "value"})

    def test_zero_subgroup_is_saved_as_none(self):
        session = self.Session()
        try:
            if session.get(SubGroup, 17) is None:
                session.add(SubGroup(id=17, name="none"))
                session.commit()
        finally:
            session.close()

        payload = [
            dict(self.measure, id="zero-1", subGroupId=0),
            dict(self.measure, id="unchanged", subGroupId=1),
            dict(self.measure, id="zero-2", subGroupId=0),
        ]
        response = self.client.post("/api/measures", json=payload)
        self.assertEqual(response.status_code, 201)
        result = self.client.get("/api/measures/user").json
        self.assertEqual({row["id"]: row["subGroupId"] for row in result},
                         {"zero-1": 17, "unchanged": 1, "zero-2": 17})

    def test_measurements_page_and_paginated_listing(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"measurements.js", response.data)

        payload = [
            dict(self.measure, id=f"oid-{index}", timestampMs=index // 2)
            for index in range(51)
        ]
        self.assertEqual(self.client.post("/api/measures", json=payload).status_code, 201)
        first = self.client.get("/api/measures").json
        self.assertEqual(first["page"], 1)
        self.assertTrue(first["hasNext"])
        self.assertEqual(len(first["measures"]), 50)
        self.assertEqual(first["measures"][0], {
            "id": "oid-50",
            "site": "Jesenice",
            "group": "SPTE",
            "subGroup": "Biomasa",
            "unit": "h",
            "meterName": "Števec Zagonov",
            "value": 12.5,
            "timestampMs": 25,
            "enteredBy": "user",
        })
        second = self.client.get("/api/measures?page=2").json
        self.assertEqual(second["page"], 2)
        self.assertFalse(second["hasNext"])
        self.assertEqual([row["id"] for row in second["measures"]], ["oid-0"])
        self.assertEqual(self.client.get("/api/measures?page=3").json["measures"], [])

    def test_listing_empty_invalid_page_and_database_error(self):
        self.assertEqual(self.client.get("/api/measures").json["measures"], [])
        for page in ("0", "-1", "1.5", "abc", "1000001", "99999999999999999999"):
            with self.subTest(page=page):
                self.assertEqual(self.client.get(f"/api/measures?page={page}").status_code, 400)
        with patch.object(server, "get_session", side_effect=SQLAlchemyError("database unavailable")):
            response = self.client.get("/api/measures")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json["error"], "Unable to retrieve measures")

    def test_listing_filters_before_pagination(self):
        payload = [
            dict(self.measure, id=f"match-{index}", timestampMs=index, siteId=2,
                 groupId=2, subGroupId=2, meterNameId=2)
            for index in range(51)
        ]
        payload.extend([
            dict(self.measure, id="wrong-site", timestampMs=100, groupId=2, subGroupId=2, meterNameId=2),
            dict(self.measure, id="wrong-group", timestampMs=101, siteId=2, subGroupId=2, meterNameId=2),
            dict(self.measure, id="wrong-subgroup", timestampMs=102, siteId=2, groupId=2, meterNameId=2),
            dict(self.measure, id="wrong-name", timestampMs=103, siteId=2, groupId=2, subGroupId=2),
        ])
        self.assertEqual(self.client.post("/api/measures", json=payload).status_code, 201)
        params = {"siteId": 2, "groupId": 2, "subGroupId": 2, "meterName": "UR"}
        first = self.client.get("/api/measures", query_string=params).json
        self.assertEqual(len(first["measures"]), 50)
        self.assertTrue(first["hasNext"])
        self.assertEqual(first["measures"][0]["id"], "match-50")
        second = self.client.get("/api/measures", query_string=dict(params, page=2)).json
        self.assertEqual([row["id"] for row in second["measures"]], ["match-0"])
        self.assertFalse(second["hasNext"])
        self.assertEqual(self.client.get("/api/measures?meterName=%25").json["measures"], [])
        self.assertEqual(self.client.get("/api/measures?meterName=_").json["measures"], [])

    def test_filter_options_and_invalid_ids(self):
        options = self.client.get("/api/measure-filters")
        self.assertEqual(options.status_code, 200)
        self.assertIn({"id": 1, "name": "Jesenice"}, options.json["sites"])
        self.assertIn({"id": 1, "name": "SPTE"}, options.json["groups"])
        self.assertIn({"id": 1, "name": "Biomasa"}, options.json["subGroups"])
        for field in ("siteId", "groupId", "subGroupId"):
            for value in ("0", "-1", "abc", "2147483648", "99999999999999999999"):
                with self.subTest(field=field, value=value):
                    self.assertEqual(self.client.get("/api/measures", query_string={field: value}).status_code, 400)
        with patch.object(server, "get_session", side_effect=SQLAlchemyError("database unavailable")):
            response = self.client.get("/api/measure-filters")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json["error"], "Unable to retrieve measure filters")

    def test_entered_by_search_combines_with_filters_before_pagination(self):
        payload = [
            dict(self.measure, id=f"match-{index}", timestampMs=index, enteredBy="Janez Novak")
            for index in range(51)
        ]
        payload.extend([
            dict(self.measure, id="wrong-user", timestampMs=100, enteredBy="Other"),
            dict(self.measure, id="wrong-site", timestampMs=101, siteId=2, enteredBy="Janez Novak"),
        ])
        self.assertEqual(self.client.post("/api/measures", json=payload).status_code, 201)
        params = {"siteId": 1, "meterName": "ZAGONOV", "enteredBy": "nOv"}
        first = self.client.get("/api/measures", query_string=params).json
        self.assertEqual(len(first["measures"]), 50)
        self.assertTrue(first["hasNext"])
        self.assertEqual(first["measures"][0]["id"], "match-50")
        second = self.client.get("/api/measures", query_string=dict(params, page=2)).json
        self.assertEqual([row["id"] for row in second["measures"]], ["match-0"])
        self.assertFalse(second["hasNext"])
        for search in ("%", "_"):
            self.assertEqual(
                self.client.get("/api/measures", query_string={"enteredBy": search}).json["measures"], []
            )

    def test_excel_export_includes_all_filtered_pages_and_safe_text(self):
        payload = [
            dict(self.measure, id=f"match-{index}", timestampMs=index, enteredBy="=Janez")
            for index in range(52)
        ]
        payload.extend([
            dict(self.measure, id="wrong-site", timestampMs=100, siteId=2, enteredBy="=Janez"),
            dict(self.measure, id="wrong-user", timestampMs=101, enteredBy="Other"),
            dict(self.measure, id="wrong-group", timestampMs=102, groupId=2, enteredBy="=Janez"),
            dict(self.measure, id="wrong-subgroup", timestampMs=103, subGroupId=2, enteredBy="=Janez"),
            dict(self.measure, id="wrong-meter", timestampMs=104, meterNameId=2, enteredBy="=Janez"),
        ])
        self.assertEqual(self.client.post("/api/measures", json=payload).status_code, 201)
        params = {"siteId": 1, "groupId": 1, "subGroupId": 1,
                  "meterName": "ZAGONOV", "enteredBy": "janez", "page": 2}
        response = self.client.get("/api/export/measures", query_string=params)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("attachment; filename=meritve.xlsx", response.headers["Content-Disposition"])
        workbook = load_workbook(BytesIO(response.data))
        sheet = workbook.active
        self.assertEqual(sheet.max_row, 53)
        self.assertEqual([cell.value for cell in sheet[1]], [
            "Čas meritve (UTC)", "Lokacija", "Skupina", "Podskupina",
            "Merilno mesto", "Vrednost", "Enota", "Vnesel", "OID",
        ])
        self.assertEqual([cell.value for cell in sheet[2]], [
            "1970-01-01T00:00:00.051+00:00", "Jesenice", "SPTE", "Biomasa",
            "Števec Zagonov", 12.5, "h", "=Janez", "match-51",
        ])
        self.assertEqual(sheet["H2"].data_type, "s")
        self.assertEqual(sheet["I53"].value, "match-0")
        workbook.close()
        response.close()

    def test_excel_export_empty_invalid_and_database_error(self):
        response = self.client.get("/api/export/measures?enteredBy=missing")
        workbook = load_workbook(BytesIO(response.data))
        self.assertEqual(workbook.active.max_row, 1)
        workbook.close()
        response.close()
        self.assertEqual(self.client.get("/api/export/measures?siteId=0").status_code, 400)
        with patch.object(server, "get_session", side_effect=SQLAlchemyError("database unavailable")):
            response = self.client.get("/api/export/measures")
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json["error"], "Unable to export measures")

    def test_excel_export_preserves_out_of_range_timestamp(self):
        timestamp = 2**63 - 1
        self.assertEqual(
            self.client.post("/api/measures", json=[dict(self.measure, timestampMs=timestamp)]).status_code, 201
        )
        response = self.client.get("/api/export/measures")
        workbook = load_workbook(BytesIO(response.data))
        self.assertEqual(workbook.active["A2"].value, f"{timestamp} ms")
        workbook.close()
        response.close()

    def test_initialization_rejects_nonempty_database(self):
        with self.assertRaisesRegex(RuntimeError, "Database is not empty"):
            initialize_database(self.engine)
        session = self.Session()
        try:
            self.assertEqual(session.query(MeterName).count(), 92)
        finally:
            session.close()

    def test_initialization_accepts_existing_empty_tables(self):
        engine = create_engine("sqlite://")
        try:
            Base.metadata.create_all(engine)
            initialize_database(engine)
            with engine.connect() as connection:
                self.assertEqual(connection.execute(select(func.count()).select_from(MeterName)).scalar(), 92)
        finally:
            engine.dispose()

    def test_initialization_rejects_other_populated_tables_before_creating_schema(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql("CREATE TABLE other_data (id INTEGER PRIMARY KEY)")
                connection.exec_driver_sql("INSERT INTO other_data (id) VALUES (1)")
            with self.assertRaisesRegex(RuntimeError, "other_data"):
                initialize_database(engine)
            self.assertEqual(inspect(engine).get_table_names(), ["other_data"])
        finally:
            engine.dispose()

    def test_initialization_rejects_shifted_reference_ids(self):
        engine = create_engine("sqlite://")
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(
                    "CREATE TABLE sites (id INTEGER PRIMARY KEY AUTOINCREMENT, name VARCHAR(255) NOT NULL UNIQUE)"
                )
                connection.exec_driver_sql("INSERT INTO sites (id, name) VALUES (9, 'Removed')")
                connection.exec_driver_sql("DELETE FROM sites")
            with self.assertRaisesRegex(RuntimeError, "Unexpected reference IDs in sites"):
                initialize_database(engine)
            with engine.connect() as connection:
                self.assertEqual(connection.execute(select(func.count()).select_from(Site)).scalar(), 0)
        finally:
            engine.dispose()

    def test_meter_name_seed_ids_and_nonunique_labels(self):
        session = self.Session()
        try:
            names = {row.id: row.name for row in session.query(MeterName).all()}
            self.assertEqual(set(names), set(range(1, 93)))
            self.assertEqual(names[1], "Števec Zagonov")
            self.assertEqual(names[7], "Toplotni števec")
            self.assertEqual(names[14], "Toplotni Števec")
            self.assertEqual(names[90], "Ur od regeneracije")
            self.assertEqual(names[92], "Števec izgub vode")
            session.add(MeterName(name=names[7]))
            session.commit()
        finally:
            session.close()

    def test_invalid_and_unknown_reference_ids_reject_batch(self):
        for field in server.REFERENCE_FIELDS:
            for invalid in (None, True, False, 0, 0.0, 2**31, "1", 999):
                if field == "subGroupId" and type(invalid) is int and invalid == 0:
                    continue
                with self.subTest(field=field, invalid=invalid):
                    bad_measure = dict(self.measure, id="bad", **{field: invalid})
                    response = self.client.post("/api/measures", json=[self.measure, bad_measure])
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(field, response.json["error"])
        session = self.Session()
        try:
            self.assertEqual(session.query(Measures).count(), 0)
        finally:
            session.close()

    def test_duplicate_oid_rejects_batch(self):
        self.assertEqual(self.client.post("/api/measures", json=[self.measure]).status_code, 201)
        response = self.client.post(
            "/api/measures", json=[dict(self.measure, id="new"), self.measure]
        )
        self.assertEqual(response.status_code, 409)
        session = self.Session()
        try:
            self.assertEqual(session.query(Measures).count(), 1)
        finally:
            session.close()

    def test_reference_values_are_editable_and_foreign_keys_are_enforced(self):
        session = self.Session()
        try:
            for model in (Site, Group, SubGroup, Unit, MeterName):
                session.add(model(name="Custom"))
            session.commit()
            ids = {field: session.query(model).filter_by(name="Custom").one().id
                   for field, model in server.REFERENCE_FIELDS.items()}
        finally:
            session.close()

        self.assertEqual(self.client.post("/api/measures", json=[dict(self.measure, **ids)]).status_code, 201)
        session = self.Session()
        try:
            site = session.query(Site).filter_by(id=ids["siteId"]).one()
            site.name = "Renamed"
            session.commit()
            session.delete(site)
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()
        finally:
            session.close()


if __name__ == "__main__":
    unittest.main()
