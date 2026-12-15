"""Separate login endpoints for Normal Registration, Secret/Duress Registration, and SOC Admin."""

from flask import Blueprint, jsonify, request, session
from sqlalchemy import select
from werkzeug.security import check_password_hash
from backend.models import Administrator, get_db_session
from backend.services.security_service import (
    get_current_admin,
    issue_admin_token,
    rate_limit,
    record_audit_log,
)

auth_bp = Blueprint("auth_routes", __name__, url_prefix="/api/auth")


def _perform_login(allowed_roles: tuple[str, ...], login_area: str):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    username = str(data.get("username", "")).strip()
    password = str(data.get("password", ""))
    if not username or not password:
        return jsonify({"error": "Username and password are required."}), 400

    db = get_db_session()
    admin = db.scalar(
        select(Administrator).where(
            Administrator.username == username, Administrator.is_active == True
        )
    )

    if not admin or not check_password_hash(admin.password_hash, password):
        record_audit_log(
            actor_type="ADMIN",
            actor_id=username,
            action="LOGIN_FAILED",
            target=login_area,
            details="Invalid credentials",
        )
        return jsonify({"error": "Invalid credentials."}), 401

    if admin.role not in allowed_roles:
        record_audit_log(
            actor_type="ADMIN",
            actor_id=username,
            action="LOGIN_ROLE_MISMATCH",
            target=login_area,
            details=f"role={admin.role} not permitted in {login_area}",
        )
        return jsonify({"error": f"Account is not authorized for {login_area}."}), 403

    session.clear()
    session["admin_id"] = admin.id
    session["admin_role"] = admin.role
    token = issue_admin_token(admin)

    record_audit_log(
        actor_type="ADMIN",
        actor_id=admin.username,
        action="LOGIN_SUCCESS",
        target=login_area,
        details=f"role={admin.role}",
    )

    return jsonify(
        {
            "authenticated": True,
            "token": token,
            "admin": {
                "id": admin.id,
                "username": admin.username,
                "full_name": admin.full_name,
                "role": admin.role,
            },
        }
    )


@auth_bp.post("/normal/login")
@rate_limit(max_requests=10, window_seconds=60, scope="login_normal")
def normal_registration_login():
    """Login 1: Normal Fingerprint Registration Portal."""
    return _perform_login(("NORMAL_ADMIN", "SUPER_ADMIN"), "NORMAL_REGISTRATION")


@auth_bp.post("/duress/login")
@rate_limit(max_requests=10, window_seconds=60, scope="login_duress")
def duress_registration_login():
    """Login 2: Secret / Duress Fingerprint Registration Portal."""
    return _perform_login(("DURESS_ADMIN", "SUPER_ADMIN"), "SECRET_DURESS_REGISTRATION")


@auth_bp.post("/admin/login")
@rate_limit(max_requests=10, window_seconds=60, scope="login_soc")
def soc_admin_login():
    """SOC Dashboard & System Administrator Login."""
    return _perform_login(("SUPER_ADMIN",), "SOC_DASHBOARD")


@auth_bp.post("/logout")
def logout():
    admin = get_current_admin()
    if admin:
        record_audit_log(
            actor_type="ADMIN",
            actor_id=admin.username,
            action="LOGOUT",
            target="session",
        )
    session.clear()
    return jsonify({"authenticated": False})


@auth_bp.get("/me")
def me():
    admin = get_current_admin()
    if not admin:
        return jsonify({"authenticated": False}), 401
    return jsonify(
        {
            "authenticated": True,
            "admin": {
                "id": admin.id,
                "username": admin.username,
                "full_name": admin.full_name,
                "role": admin.role,
            },
        }
    )

