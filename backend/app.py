"""Flask application factory & entry point for DuoGuard v2 (SQLite dev / PostgreSQL prod)."""

import re
from flask import Flask, jsonify, request
from flask_cors import CORS
from backend.config.settings import Settings
from backend.models import get_db_session, setup_database, utc_now_ts
from backend.routes.auth_routes import auth_bp
from backend.routes.challenge_routes import challenge_bp
from backend.routes.dashboard_routes import dashboard_bp
from backend.routes.device_routes import device_bp
from backend.routes.enrollment_routes import duress_reg_bp, normal_reg_bp
from backend.services.discovery_service import start_udp_discovery_if_enabled
from backend.services.security_service import check_database_connected
from backend.services.serial_bridge import start_serial_bridge_if_enabled


def create_app(overrides: dict | None = None) -> Flask:
    """Create and configure the modular DuoGuard Flask backend."""
    app = Flask(__name__)
    app.config.from_object(Settings)
    if overrides:
        app.config.update(overrides)

    cors_origins: list = list(app.config["CORS_ORIGINS"])
    if app.config.get("FLASK_ENV") != "production" and not app.config.get("TESTING"):
        # Allow local LAN HTTP frontends (e.g. phone/laptop testing via Wi-Fi IP) in dev
        cors_origins.append(
            re.compile(r"^http://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[01])\.\d+\.\d+)(:\d+)?$")
        )

    CORS(
        app,
        resources={r"/api/*": {"origins": cors_origins}},
        supports_credentials=True,
        allow_headers=["Content-Type", "Authorization"],
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    )

    setup_database(app)

    @app.teardown_appcontext
    def remove_sa_session(exception=None):
        sa_session = app.extensions.get("sa_session")
        if sa_session is not None:
            sa_session.remove()

    @app.after_request
    def apply_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.path.startswith("/api/"):
            response.headers.setdefault(
                "Cache-Control", "no-store, no-cache, must-revalidate, max-age=0"
            )
        return response

    app.register_blueprint(auth_bp)
    app.register_blueprint(challenge_bp)
    app.register_blueprint(normal_reg_bp)
    app.register_blueprint(duress_reg_bp)
    app.register_blueprint(device_bp)
    app.register_blueprint(dashboard_bp)

    start_serial_bridge_if_enabled(app)
    start_udp_discovery_if_enabled(app)

    @app.get("/api/health")
    def health():
        db_ok = check_database_connected(get_db_session())
        return jsonify(
            {
                "status": "ok" if db_ok else "degraded",
                "database": "CONNECTED" if db_ok else "ERROR",
                "service": "duoguard-backend",
                "version": "2.1",
                "server_ts": utc_now_ts(),
            }
        ), (200 if db_ok else 503)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)

