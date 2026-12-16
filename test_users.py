import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.mysql import DOUBLE
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from werkzeug.security import check_password_hash

import app as server
import users
from init_db import initialize_database
from init_users_db import initialize_users
from model import User


@compiles(DOUBLE, "sqlite")
def compile_mysql_double_for_sqlite(_type, _compiler, **_kwargs):
    return "FLOAT"


class UserApiTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        initialize_users(self.engine, "123456")
        self.Session = sessionmaker(bind=self.engine)
        session_patch = patch.object(users, "get_session", side_effect=lambda *args: self.Session())
        session_patch.start()
        self.addCleanup(session_patch.stop)
        self.original_secret = server.app.secret_key
        server.app.secret_key = "x" * 40
        self.addCleanup(setattr, server.app, "secret_key", self.original_secret)
        self.original_config = server.app.config["LOAD_DATABASE_CONFIG"]
        server.app.config["LOAD_DATABASE_CONFIG"] = lambda: ("host", "user", "password", "db")
        self.addCleanup(server.app.config.__setitem__, "LOAD_DATABASE_CONFIG", self.original_config)
        self.client = server.app.test_client()

    def login(self, user_id="ADMIN", pin="123456", client=None):
        return (client or self.client).post("/api/auth/login", json={"id": user_id, "pin": pin})

    def test_seed_public_catalog_and_preservation(self):
        response = self.client.get("/api/users")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json), 8)
        self.assertIn({"id": "TOMAZ", "displayName": "Tomaž", "role": "USER"}, response.json)
        self.assertTrue(all(set(row) == {"id", "displayName", "role"} for row in response.json))
        with self.Session() as session:
            admin = session.get(User, "ADMIN")
            self.assertTrue(check_password_hash(admin.pinHash, "123456"))
            self.assertIsNone(session.get(User, "JURE").pinHash)
        with self.assertRaisesRegex(RuntimeError, "already has a PIN"):
            initialize_users(self.engine, "654321")
        with self.Session() as session:
            self.assertTrue(check_password_hash(session.get(User, "ADMIN").pinHash, "123456"))

    def test_fresh_database_also_seeds_users_without_pins(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        initialize_database(engine)
        with engine.connect() as connection:
            rows = connection.execute(select(User)).all()
        self.assertEqual(len(rows), 8)
        self.assertTrue(all(row.pinHash is None for row in rows))

    def test_login_management_and_deactivation(self):
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        self.assertEqual(self.login("JURE", "123456").status_code, 401)
        self.assertEqual(self.login().status_code, 200)
        response = self.client.post("/api/admin/users", json={
            "id": "TEST", "displayName": "Test", "role": "USER", "pin": "987654",
        })
        self.assertEqual(response.status_code, 201)
        self.assertEqual(set(response.json), {"id", "displayName", "role", "active", "hasPin"})
        self.assertEqual(self.client.post("/api/admin/users", json={
            "id": "TEST", "displayName": "Test", "role": "USER", "pin": "987654",
        }).status_code, 409)
        other = server.app.test_client()
        self.assertEqual(self.login("TEST", "987654", other).status_code, 200)
        self.assertEqual(other.get("/api/admin/users").status_code, 401)
        response = self.client.put("/api/admin/users/TEST", json={
            "displayName": "Novo ime", "role": "ADMIN", "pin": "246810",
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.login("TEST", "987654", other).status_code, 401)
        self.assertEqual(self.login("TEST", "246810", other).status_code, 200)
        self.assertEqual(other.get("/api/admin/users").status_code, 200)
        self.assertEqual(self.client.put("/api/admin/users/TEST", json={"active": False}).status_code, 200)
        self.assertEqual(other.get("/api/admin/users").status_code, 401)
        self.assertNotIn("TEST", [user["id"] for user in self.client.get("/api/users").json])
        self.assertEqual(self.login("TEST", "246810", other).status_code, 401)
        self.assertEqual(self.client.put("/api/admin/users/TEST", json={"active": True}).status_code, 200)
        self.assertEqual(self.login("TEST", "246810", other).status_code, 200)

    def test_admin_cannot_disable_or_demote_self(self):
        self.login()
        for data in ({"active": False}, {"role": "USER"}):
            self.assertEqual(self.client.put("/api/admin/users/ADMIN", json=data).status_code, 400)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 200)

    def test_pin_reset_revokes_existing_admin_session(self):
        self.login()
        other = server.app.test_client()
        self.login(client=other)
        self.assertEqual(self.client.put("/api/admin/users/ADMIN", json={"pin": "999999"}).status_code, 200)
        self.assertEqual(other.get("/api/admin/users").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        self.assertEqual(self.login(pin="999999").status_code, 200)

    def test_failed_logins_lock_account_and_admin_can_reset(self):
        self.login()
        self.client.put("/api/admin/users/JURE", json={"pin": "765432"})
        for _ in range(users.LOCK_ATTEMPTS):
            self.assertEqual(self.login("JURE", "0000", server.app.test_client()).status_code, 401)
        self.assertEqual(self.login("JURE", "765432", server.app.test_client()).status_code, 429)
        self.assertEqual(self.client.put("/api/admin/users/JURE", json={"pin": "765432"}).status_code, 200)
        self.assertEqual(self.login("JURE", "765432", server.app.test_client()).status_code, 200)

    def test_invalid_inputs_and_configuration(self):
        server.app.secret_key = None
        with patch.object(users, "get_session") as get_session:
            response = self.login()
        self.assertEqual((response.status_code, response.json), (503, {"error": "Login is not configured"}))
        get_session.assert_not_called()
        server.app.secret_key = "short"
        self.assertEqual(self.login().status_code, 503)
        server.app.secret_key = "x" * 40
        self.assertEqual(self.client.post("/api/auth/login", data={"id": "ADMIN", "pin": "123456"}).status_code, 400)
        self.login()
        for data in ({"role": "ROOT"}, {"active": 1}, {"pin": "１２３４"}, {"displayName": " "}):
            self.assertEqual(self.client.put("/api/admin/users/JURE", json=data).status_code, 400)
        with self.client.session_transaction() as cookie:
            old_session = dict(cookie)
        self.assertEqual(self.client.post("/api/auth/logout", json={}).status_code, 204)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)
        with self.client.session_transaction() as cookie:
            cookie.update(old_session)
        self.assertEqual(self.client.get("/api/admin/users").status_code, 401)


if __name__ == "__main__":
    unittest.main()
