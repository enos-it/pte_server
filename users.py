import re
import time
from functools import wraps

from flask import Blueprint, current_app, jsonify, render_template, request, session
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash

from model import User, get_session


users = Blueprint("users", __name__)
LOCK_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60


def valid_pin(pin):
    return isinstance(pin, str) and pin.isascii() and pin.isdigit() and 4 <= len(pin) <= 12


def profile(user):
    return {"id": user.id, "displayName": user.displayName, "role": user.role}


def management_profile(user):
    return {**profile(user), "active": user.active, "hasPin": user.pinHash is not None}


def db_session():
    return get_session(*current_app.config["LOAD_DATABASE_CONFIG"]())


def login_configured():
    key = current_app.secret_key
    return isinstance(key, (str, bytes)) and len(key) >= 32


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not login_configured():
            return jsonify(error="Login is not configured"), 503
        db = None
        try:
            db = db_session()
            admins = db.query(User).filter_by(role="ADMIN", active=True).order_by(User.id).with_for_update().all()
            user = next((row for row in admins if row.id == session.get("user_id")), None)
            if (user is None or not user.active or user.role != "ADMIN"
                    or user.sessionVersion != session.get("session_version")):
                session.clear()
                return jsonify(error="Administrator login required"), 401
            return fn(db, user, *args, **kwargs)
        except SQLAlchemyError:
            if db is not None:
                db.rollback()
            current_app.logger.exception("User management database error")
            return jsonify(error="Unable to manage users"), 500
        finally:
            if db is not None:
                db.close()
    return wrapper


def json_object():
    data = request.get_json(silent=True) if request.is_json else None
    return data if isinstance(data, dict) else None


def valid_name(value):
    return isinstance(value, str) and 1 <= len(value.strip()) <= 100


@users.get("/users")
def users_page():
    return render_template("users.html")


@users.get("/api/users")
def list_users():
    db = None
    try:
        db = db_session()
        return jsonify([profile(user) for user in db.query(User).filter_by(active=True).order_by(User.id).all()])
    except SQLAlchemyError:
        current_app.logger.exception("Failed to retrieve users")
        return jsonify(error="Unable to retrieve users"), 500
    finally:
        if db is not None:
            db.close()


@users.post("/api/auth/login")
def login():
    if not login_configured():
        return jsonify(error="Login is not configured"), 503
    data = json_object()
    if data is None or not isinstance(data.get("id"), str) or not valid_pin(data.get("pin")):
        return jsonify(error="Invalid login data"), 400
    user_id = data["id"].upper()
    if not re.fullmatch(r"[A-Z0-9_]{1,50}", user_id):
        return jsonify(error="Invalid login data"), 400
    session.clear()
    db = None
    try:
        db = db_session()
        user = db.query(User).filter_by(id=user_id).with_for_update().one_or_none()
        now = int(time.time())
        if user is None or not user.active or user.pinHash is None:
            return jsonify(error="Invalid credentials"), 401
        if user.lockedUntil > now:
            return jsonify(error="Account temporarily locked"), 429
        if not check_password_hash(user.pinHash, data["pin"]):
            user.failedAttempts += 1
            if user.failedAttempts >= LOCK_ATTEMPTS:
                user.failedAttempts = 0
                user.lockedUntil = now + LOCK_SECONDS
            db.commit()
            return jsonify(error="Invalid credentials"), 401
        user.failedAttempts = 0
        user.lockedUntil = 0
        result = profile(user)
        version = user.sessionVersion
        db.commit()
        session["user_id"] = user_id
        session["session_version"] = version
        return jsonify(result)
    except SQLAlchemyError:
        if db is not None:
            db.rollback()
        current_app.logger.exception("Login database error")
        return jsonify(error="Unable to log in"), 500
    finally:
        if db is not None:
            db.close()


@users.post("/api/auth/logout")
def logout():
    if not login_configured():
        return jsonify(error="Login is not configured"), 503
    if json_object() is None:
        return jsonify(error="JSON object required"), 400
    db = None
    try:
        if session.get("user_id"):
            db = db_session()
            user = db.query(User).filter_by(id=session["user_id"]).with_for_update().one_or_none()
            if user is not None and user.sessionVersion == session.get("session_version"):
                user.sessionVersion += 1
                db.commit()
        session.clear()
        return "", 204
    except SQLAlchemyError:
        if db is not None:
            db.rollback()
        current_app.logger.exception("Logout database error")
        return jsonify(error="Unable to log out"), 500
    finally:
        if db is not None:
            db.close()


@users.get("/api/admin/users")
@admin_required
def list_admin_users(db, _admin):
    return jsonify([management_profile(user) for user in db.query(User).order_by(User.id).all()])


@users.post("/api/admin/users")
@admin_required
def create_user(db, _admin):
    data = json_object()
    if data is None:
        return jsonify(error="JSON object required"), 400
    user_id, name, role, pin = (data.get(key) for key in ("id", "displayName", "role", "pin"))
    if (not isinstance(user_id, str) or not re.fullmatch(r"[A-Z0-9_]{1,50}", user_id)
            or not valid_name(name) or role not in ("USER", "ADMIN") or not valid_pin(pin)):
        return jsonify(error="Invalid user data"), 400
    user = User(id=user_id, displayName=name.strip(), role=role, pinHash=generate_password_hash(pin))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return jsonify(error="User ID already exists"), 409
    return jsonify(management_profile(user)), 201


@users.put("/api/admin/users/<user_id>")
@admin_required
def update_user(db, admin, user_id):
    data = json_object()
    if data is None or not data or set(data) - {"displayName", "role", "active", "pin"}:
        return jsonify(error="Invalid user data"), 400
    if (("displayName" in data and not valid_name(data["displayName"]))
            or ("role" in data and data["role"] not in ("USER", "ADMIN"))
            or ("active" in data and not isinstance(data["active"], bool))
            or ("pin" in data and not valid_pin(data["pin"]))):
        return jsonify(error="Invalid user data"), 400
    user = db.query(User).filter_by(id=user_id).with_for_update().one_or_none()
    if user is None:
        return jsonify(error="User not found"), 404
    if user.id == admin.id and (data.get("role", user.role) != "ADMIN" or data.get("active") is False):
        return jsonify(error="Cannot deactivate or demote your own account"), 400
    if "displayName" in data:
        user.displayName = data["displayName"].strip()
    if "role" in data and data["role"] != user.role:
        user.role = data["role"]
        user.sessionVersion += 1
    if "active" in data and data["active"] != user.active:
        user.active = data["active"]
        user.sessionVersion += 1
    if "pin" in data:
        user.pinHash = generate_password_hash(data["pin"])
        user.failedAttempts = 0
        user.lockedUntil = 0
        user.sessionVersion += 1
    db.commit()
    return jsonify(management_profile(user))
