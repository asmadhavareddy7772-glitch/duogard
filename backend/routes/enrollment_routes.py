"""Separate Normal (Login 1) and Secret/Duress (Login 2) user & fingerprint management APIs."""

import json
import secrets
from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import select
from backend.models import (
    Device,
    DeviceStatus,
    EnrollmentJob,
    Fingerprint,
    User,
    get_db_session,
    utc_now_iso,
    utc_now_ts,
)
from backend.services.security_service import (
    get_live_device_snapshot,
    record_audit_log,
    require_roles,
)

normal_reg_bp = Blueprint("normal_reg", __name__, url_prefix="/api/normal")
duress_reg_bp = Blueprint("duress_reg", __name__, url_prefix="/api/duress")


def _compute_slots(db, device_id: str) -> tuple[int, list[int], list[int]]:
    device = db.scalar(select(Device).where(Device.device_id == device_id))
    dev_stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    capacity = (dev_stat.sensor_capacity if dev_stat else None) or (device.sensor_capacity if device else 300)

    sensor_occupied: set[int] = set()
    if dev_stat and dev_stat.occupied_slots_json:
        try:
            sensor_occupied = {int(x) for x in json.loads(dev_stat.occupied_slots_json)}
        except Exception:
            sensor_occupied = set()

    db_occupied = set(
        db.scalars(
            select(Fingerprint.finger_id).where(
                Fingerprint.device_id == device_id,
                Fingerprint.status != "REMOVED",
            )
        ).all()
    )
    # Protect slots #1 and #2 if reserved/occupied, plus any sensor or DB occupied slots
    occupied = sorted(sensor_occupied | db_occupied)
    occupied_set = set(occupied)
    available = [slot for slot in range(1, capacity + 1) if slot not in occupied_set]
    return capacity, occupied, available


def _create_enrollment_job(db, device_id: str, classification: str, finger_id: int, user_id: int | None, internal_id: str):
    capacity, occupied, _ = _compute_slots(db, device_id)
    if finger_id < 1 or finger_id > capacity:
        return None, (f"finger_id must be between 1 and sensor capacity ({capacity}).", 400)
    if finger_id in occupied:
        return None, (f"Slot #{finger_id} is already occupied in sensor or database. Choose an unused ID.", 409)

    existing_pending = db.scalar(
        select(EnrollmentJob).where(
            EnrollmentJob.device_id == device_id,
            EnrollmentJob.finger_id == finger_id,
            EnrollmentJob.status.in_(["PENDING", "IN_PROGRESS"]),
            EnrollmentJob.expires_ts >= utc_now_ts(),
        )
    )
    if existing_pending:
        return None, (f"An enrollment job for slot #{finger_id} is already in progress.", 409)

    now_ts = utc_now_ts()
    ttl = current_app.config.get("ENROLL_JOB_TTL_SECONDS", 120)
    job = EnrollmentJob(
        job_id=secrets.token_urlsafe(16),
        device_id=device_id,
        requested_by=g.admin.username,
        user_id=user_id,
        internal_identifier=internal_id,
        finger_id=finger_id,
        classification=classification,
        status="PENDING",
        created_ts=now_ts,
        expires_ts=now_ts + ttl,
        created_at=utc_now_iso(),
    )
    db.add(job)
    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action=f"{classification}_ENROLL_JOB_CREATED",
        target=f"{device_id}:slot#{finger_id}",
        details=f"job_id={job.job_id}, user_id={user_id}",
        commit=False,
    )
    db.commit()
    return job, None


def _serialize_job(job: EnrollmentJob) -> dict:
    return {
        "job_id": job.job_id,
        "device_id": job.device_id,
        "finger_id": job.finger_id,
        "classification": job.classification,
        "status": job.status,
        "progress_step": job.progress_step,
        "progress_message": job.progress_message,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "completed_at": job.completed_at,
    }


# ---------------- LOGIN 1: NORMAL FINGERPRINT MANAGEMENT ----------------

@normal_reg_bp.get("/users")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def list_users():
    db = get_db_session()
    users = db.scalars(select(User).order_by(User.id.desc())).all()
    return jsonify(
        {
            "users": [
                {
                    "id": u.id,
                    "full_name": u.full_name,
                    "user_code": u.user_code,
                    "department": u.department,
                    "is_active": u.is_active,
                    "created_at": u.created_at,
                }
                for u in users
            ]
        }
    )


@normal_reg_bp.post("/users")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def create_user():
    data = request.get_json(silent=True) or {}
    full_name = str(data.get("full_name", "")).strip()
    user_code = str(data.get("user_code", "")).strip()[:64]
    department = str(data.get("department", "")).strip()[:120]
    if not full_name or len(full_name) > 120:
        return jsonify({"error": "Valid user full_name (1-120 chars) is required."}), 400

    db = get_db_session()
    user = User(
        full_name=full_name,
        user_code=user_code,
        department=department,
        is_active=True,
        created_at=utc_now_iso(),
    )
    db.add(user)
    db.flush()
    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="USER_CREATED",
        target=f"user:{user.id}",
        details=f"full_name={full_name}, user_code={user_code}",
        commit=False,
    )
    db.commit()
    return (
        jsonify(
            {
                "user": {
                    "id": user.id,
                    "full_name": user.full_name,
                    "user_code": user.user_code,
                    "department": user.department,
                    "is_active": user.is_active,
                    "created_at": user.created_at,
                }
            }
        ),
        201,
    )


@normal_reg_bp.get("/slots")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def normal_slots():
    device_id = request.args.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]
    db = get_db_session()
    capacity, occupied, available = _compute_slots(db, device_id)
    return jsonify(
        {
            "device_id": device_id,
            "capacity": capacity,
            "occupied_slots": occupied,
            "available_slots": available,
            "live_status": get_live_device_snapshot(db, device_id),
        }
    )


@normal_reg_bp.get("/fingerprints")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def list_normal_fingerprints():
    db = get_db_session()
    rows = db.execute(
        select(Fingerprint, User)
        .outerjoin(User, Fingerprint.user_id == User.id)
        .where(Fingerprint.classification == "NORMAL", Fingerprint.status != "REMOVED")
        .order_by(Fingerprint.finger_id.asc())
    ).all()
    return jsonify(
        {
            "fingerprints": [
                {
                    "id": fp.id,
                    "device_id": fp.device_id,
                    "user_id": fp.user_id,
                    "user_name": u.full_name if u else fp.internal_identifier,
                    "user_code": u.user_code if u else "",
                    "finger_id": fp.finger_id,
                    "type": fp.classification,
                    "status": fp.status,
                    "enrolled_at": fp.enrolled_at,
                }
                for fp, u in rows
            ]
        }
    )


@normal_reg_bp.post("/enroll")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def start_normal_enrollment():
    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    user_id = data.get("user_id")
    finger_id = data.get("finger_id")

    if isinstance(finger_id, bool) or not isinstance(finger_id, int):
        return jsonify({"error": "finger_id must be an integer."}), 400
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        return jsonify({"error": "user_id is required for normal fingerprint registration."}), 400

    db = get_db_session()
    user = db.get(User, user_id)
    if not user or not user.is_active:
        return jsonify({"error": "Selected user not found or inactive."}), 404

    job, err = _create_enrollment_job(db, device_id, "NORMAL", finger_id, user.id, user.full_name)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"job": _serialize_job(job)}), 201


def _sync_usb_slot_record(db, device_id: str, classification: str, finger_id: int, user_id: int | None, internal_id: str):
    device = db.scalar(select(Device).where(Device.device_id == device_id, Device.is_active == True))
    if not device:
        return None, ("Device not registered or inactive.", 404)

    capacity = device.sensor_capacity or 300
    if finger_id < 1 or finger_id > capacity:
        return None, (f"finger_id must be between 1 and {capacity}.", 400)

    existing_fp = db.scalar(
        select(Fingerprint).where(
            Fingerprint.device_id == device_id,
            Fingerprint.finger_id == finger_id,
            Fingerprint.status != "REMOVED",
        )
    )
    if existing_fp:
        return None, (f"Slot #{finger_id} is already registered in database ({existing_fp.classification}).", 409)

    now_iso = utc_now_iso()
    fp = Fingerprint(
        device_id=device_id,
        user_id=user_id,
        internal_identifier=internal_id,
        finger_id=finger_id,
        classification=classification,
        status="ACTIVE",
        enrolled_at=now_iso,
        updated_at=now_iso,
    )
    db.add(fp)

    stat = db.scalar(select(DeviceStatus).where(DeviceStatus.device_id == device_id))
    if stat:
        try:
            occ = set(json.loads(stat.occupied_slots_json or "[]"))
        except Exception:
            occ = set()
        occ.add(finger_id)
        stat.occupied_slots_json = json.dumps(sorted(occ))
        stat.last_communication_at = now_iso

    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action=f"{classification}_USB_FINGERPRINT_REGISTERED",
        target=f"{device_id}:slot#{finger_id}",
        details=f"user_id={user_id}, label={internal_id}",
        commit=False,
    )
    db.commit()
    return fp, None


@normal_reg_bp.post("/usb-register")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def register_normal_usb_slot():
    """Persist a verified USB Web Serial AS608 NORMAL fingerprint slot in PostgreSQL."""
    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    finger_id = data.get("finger_id")
    user_id = data.get("user_id")
    full_name = str(data.get("full_name", "")).strip()[:120]

    if isinstance(finger_id, bool) or not isinstance(finger_id, int):
        return jsonify({"error": "finger_id must be an integer."}), 400

    db = get_db_session()
    user = None
    if isinstance(user_id, int) and not isinstance(user_id, bool):
        user = db.get(User, user_id)
    if not user:
        if not full_name:
            return jsonify({"error": "Select an existing user or provide full_name."}), 400
        user = User(
            full_name=full_name,
            user_code=str(data.get("user_code", "")).strip()[:64],
            department=str(data.get("department", "")).strip()[:120],
            is_active=True,
            created_at=utc_now_iso(),
        )
        db.add(user)
        db.flush()

    fp, err = _sync_usb_slot_record(db, device_id, "NORMAL", finger_id, user.id, user.full_name)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify(
        {
            "fingerprint": {
                "id": fp.id,
                "finger_id": fp.finger_id,
                "user_id": user.id,
                "user_name": user.full_name,
                "type": fp.classification,
                "status": fp.status,
                "enrolled_at": fp.enrolled_at,
            }
        }
    ), 201


@normal_reg_bp.get("/enroll/<job_id>")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def get_normal_enroll_status(job_id: str):
    db = get_db_session()
    job = db.get(EnrollmentJob, job_id)
    if not job or job.classification != "NORMAL":
        return jsonify({"error": "Enrollment job not found."}), 404
    return jsonify({"job": _serialize_job(job)})


@normal_reg_bp.patch("/fingerprints/<int:fp_id>")
@require_roles("NORMAL_ADMIN", "SUPER_ADMIN")
def update_normal_fingerprint(fp_id: int):
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip().upper()
    if new_status not in {"ACTIVE", "DISABLED", "REMOVED"}:
        return jsonify({"error": "Status must be ACTIVE, DISABLED, or REMOVED."}), 400

    db = get_db_session()
    fp = db.get(Fingerprint, fp_id)
    if not fp or fp.classification != "NORMAL":
        return jsonify({"error": "Normal fingerprint record not found."}), 404

    fp.status = new_status
    fp.updated_at = utc_now_iso()
    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="NORMAL_FINGERPRINT_STATUS_CHANGED",
        target=f"fp:{fp.id}:slot#{fp.finger_id}",
        details=f"status={new_status}",
        commit=False,
    )
    db.commit()
    return jsonify({"id": fp.id, "finger_id": fp.finger_id, "status": fp.status})


# ---------------- LOGIN 2: SECRET / DURESS FINGERPRINT MANAGEMENT ----------------

@duress_reg_bp.get("/slots")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def duress_slots():
    device_id = request.args.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]
    db = get_db_session()
    capacity, occupied, available = _compute_slots(db, device_id)
    return jsonify(
        {
            "device_id": device_id,
            "capacity": capacity,
            "occupied_slots": occupied,
            "available_slots": available,
            "live_status": get_live_device_snapshot(db, device_id),
        }
    )


@duress_reg_bp.get("/fingerprints")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def list_duress_fingerprints():
    db = get_db_session()
    rows = db.execute(
        select(Fingerprint, User)
        .outerjoin(User, Fingerprint.user_id == User.id)
        .where(Fingerprint.classification == "DURESS", Fingerprint.status != "REMOVED")
        .order_by(Fingerprint.finger_id.asc())
    ).all()
    return jsonify(
        {
            "fingerprints": [
                {
                    "id": fp.id,
                    "device_id": fp.device_id,
                    "user_id": fp.user_id,
                    "internal_identifier": fp.internal_identifier or (u.full_name if u else ""),
                    "finger_id": fp.finger_id,
                    "type": fp.classification,
                    "status": fp.status,
                    "enrolled_at": fp.enrolled_at,
                }
                for fp, u in rows
            ]
        }
    )


@duress_reg_bp.post("/enroll")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def start_duress_enrollment():
    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    finger_id = data.get("finger_id")
    user_id = data.get("user_id")
    internal_id = str(data.get("internal_identifier", "")).strip()[:120]

    if isinstance(finger_id, bool) or not isinstance(finger_id, int):
        return jsonify({"error": "finger_id must be an integer."}), 400
    if not internal_id and user_id is None:
        return jsonify({"error": "Provide internal_identifier or user_id for duress tracking."}), 400

    db = get_db_session()
    if user_id is not None:
        user = db.get(User, user_id)
        if not user:
            return jsonify({"error": "Associated user_id not found."}), 404
        if not internal_id:
            internal_id = f"{user.full_name} (Duress)"

    job, err = _create_enrollment_job(db, device_id, "DURESS", finger_id, user_id, internal_id)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"job": _serialize_job(job)}), 201


@duress_reg_bp.get("/enroll/<job_id>")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def get_duress_enroll_status(job_id: str):
    db = get_db_session()
    job = db.get(EnrollmentJob, job_id)
    if not job or job.classification != "DURESS":
        return jsonify({"error": "Enrollment job not found."}), 404
    return jsonify({"job": _serialize_job(job)})


@duress_reg_bp.patch("/fingerprints/<int:fp_id>")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def update_duress_fingerprint(fp_id: int):
    data = request.get_json(silent=True) or {}
    new_status = str(data.get("status", "")).strip().upper()
    if new_status not in {"ACTIVE", "DISABLED", "REMOVED"}:
        return jsonify({"error": "Status must be ACTIVE, DISABLED, or REMOVED."}), 400

    db = get_db_session()
    fp = db.get(Fingerprint, fp_id)
    if not fp or fp.classification != "DURESS":
        return jsonify({"error": "Secret fingerprint record not found."}), 404

    fp.status = new_status
    fp.updated_at = utc_now_iso()
    record_audit_log(
        actor_type="ADMIN",
        actor_id=g.admin.username,
        action="DURESS_FINGERPRINT_STATUS_CHANGED",
        target=f"fp:{fp.id}:slot#{fp.finger_id}",
        details=f"status={new_status}",
        commit=False,
    )
    db.commit()
    return jsonify({"id": fp.id, "finger_id": fp.finger_id, "status": fp.status})


@duress_reg_bp.post("/usb-register")
@require_roles("DURESS_ADMIN", "SUPER_ADMIN")
def register_duress_usb_slot():
    """Persist a verified USB Web Serial AS608 SECRET/DURESS fingerprint slot in PostgreSQL."""
    data = request.get_json(silent=True) or {}
    device_id = str(data.get("device_id") or current_app.config["DEFAULT_DEVICE_ID"]).strip()
    finger_id = data.get("finger_id")
    internal_id = str(data.get("internal_identifier", "")).strip()[:120]

    if isinstance(finger_id, bool) or not isinstance(finger_id, int):
        return jsonify({"error": "finger_id must be an integer."}), 400
    if not internal_id:
        return jsonify({"error": "internal_identifier label is required for secret fingerprint."}), 400

    db = get_db_session()
    fp, err = _sync_usb_slot_record(db, device_id, "DURESS", finger_id, None, internal_id)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify(
        {
            "fingerprint": {
                "id": fp.id,
                "finger_id": fp.finger_id,
                "internal_identifier": fp.internal_identifier,
                "type": fp.classification,
                "status": fp.status,
                "enrolled_at": fp.enrolled_at,
            }
        }
    ), 201

