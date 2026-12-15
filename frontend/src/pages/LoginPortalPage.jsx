import React, { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiRequest, setToken } from "../services/api";

export default function LoginPortalPage({
  title,
  subtitle,
  endpoint,
  authArea,
  redirectTo,
  accentClass = "text-info",
  icon = "bi-shield-lock",
  defaultUsername = "",
}) {
  const navigate = useNavigate();
  const [username, setUsername] = useState(defaultUsername);
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError("");
    setLoading(true);

    const { ok, data } = await apiRequest(endpoint, {
      method: "POST",
      body: { username: username.trim(), password },
    });

    setLoading(false);
    if (ok && data.authenticated && data.token) {
      setToken(authArea, data.token);
      navigate(redirectTo);
      return;
    }
    setError(data.error || "Sign in failed.");
  };

  return (
    <div className="container py-5">
      <div className="row justify-content-center mt-3">
        <div className="col-md-6 col-lg-5">
          <div className="dg-card p-4 p-md-5">
            <div className="text-center mb-4">
              <span className="dg-brand-icon mb-3">
                <i className={`bi ${icon}`} />
              </span>
              <h1 className={`h4 fw-bold mb-1 ${accentClass}`}>{title}</h1>
              <small className="text-secondary">{subtitle}</small>
            </div>

            {error && <div className="alert alert-danger py-2 small">{error}</div>}

            <form onSubmit={handleSubmit}>
              <div className="mb-3">
                <label className="form-label small text-secondary">Username</label>
                <input
                  type="text"
                  className="form-control dg-input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                  autoComplete="username"
                />
              </div>
              <div className="mb-4">
                <label className="form-label small text-secondary">Password</label>
                <input
                  type="password"
                  className="form-control dg-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  autoComplete="current-password"
                />
              </div>
              <button type="submit" disabled={loading} className="btn btn-primary w-100 fw-semibold">
                {loading ? "Signing In..." : "Sign In"}
              </button>
            </form>

            <div className="text-center mt-4 pt-3 border-top border-secondary-subtle">
              <Link to="/" className="text-info text-decoration-none small">
                <i className="bi bi-arrow-left me-1" /> Back to DuoGuard Home
              </Link>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

