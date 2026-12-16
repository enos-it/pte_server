from getpass import getpass

from sqlalchemy import select
from werkzeug.security import generate_password_hash

from app import load_database_config
from model import User, get_engine
from users import valid_pin


INITIAL_USERS = (
    ("JURE", "Jure", "USER"),
    ("LUKA", "Luka", "USER"),
    ("JAN", "Jan", "USER"),
    ("TOMAZ", "Tomaž", "USER"),
    ("JANEZ", "Janez", "USER"),
    ("DARKO", "Darko", "USER"),
    ("VAJNAR", "Vajnar", "USER"),
    ("ADMIN", "Admin", "ADMIN"),
)


def seed_users(connection):
    if connection.execute(select(User.id).limit(1)).first():
        return False
    connection.execute(User.__table__.insert(), [
        {"id": user_id, "displayName": name, "role": role}
        for user_id, name, role in INITIAL_USERS
    ])
    return True


def initialize_users(engine, admin_pin):
    if not valid_pin(admin_pin):
        raise ValueError("PIN must contain 4 to 12 ASCII digits")
    with engine.begin() as connection:
        User.__table__.create(connection, checkfirst=True)
        seed_users(connection)
        admin = connection.execute(select(User).where(User.id == "ADMIN").with_for_update()).first()
        if admin is None or admin.role != "ADMIN" or not admin.active:
            raise RuntimeError("An active ADMIN account is required; existing users were not changed")
        if admin.pinHash is not None:
            raise RuntimeError("ADMIN already has a PIN; existing users were not changed")
        connection.execute(
            User.__table__.update().where(User.id == "ADMIN")
            .values(pinHash=generate_password_hash(admin_pin))
        )


if __name__ == "__main__":
    pin = getpass("Initial ADMIN PIN (4-12 digits): ")
    if pin != getpass("Repeat PIN: "):
        raise SystemExit("PINs do not match")
    initialize_users(get_engine(*load_database_config()), pin)
    print("Users initialized; set PINs for the other users in user management.")
