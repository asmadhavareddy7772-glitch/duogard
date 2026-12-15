import React from "react";
import { Link, NavLink, useNavigate } from "react-router-dom";
import { apiRequest, setToken } from "../services/api";

export default function AdminLayout({ title, subtitle, children }) {
  const navigate = useNavigate();

  const handleLogout = async () => {
    await apiRequest("/api/auth/logout", { method: "POST", authArea: "admin" });
    setToken("admin", "");
    navigate("/admin/login");
  };

  return (
    <div className="dg-shell">
      <aside className="dg-sidebar">
        <Link to="/" className="d-flex align-items-center gap-2 text-decoration-none text-white pb-3 mb-3 border-bottom border-secondary-subtle">
          <span className="dg-brand-icon">
            <i className="bi bi-fingerprint" />
          </span>
          <div>
            <div className="fw-bold fs-5 lh-1">DuoGuard</div>
            <small className="text-info dg-mono" style={{ fontSize: "0.7rem" }}>
              SOC CONSOLE
            </small>
          </div>
        </Link>

        <nav className="flex-grow-1">
          <NavLink to="/admin/dashboard" className={({ isActive }) => `dg-nav-link ${isActive ? "active" : ""}`}>
            <i className="bi bi-speedometer2" /> Dashboard
          </NavLink>
          <NavLink to="/admin/history" className={({ isActive }) => `dg-nav-link ${isActive ? "active" : ""}`}>
            <i className="bi bi-clock-history" /> Auth History
          </NavLink>
          <NavLink to="/admin/incidents" className={({ isActive }) => `dg-nav-link ${isActive ? "active" : ""}`}>
            <i className="bi bi-shield-exclamation text-danger" /> Duress Alerts
          </NavLink>
          <NavLink to="/admin/devices" className={({ isActive }) => `dg-nav-link ${isActive ? "active" : ""}`}>
            <i className="bi bi-cpu" /> Devices
          </NavLink>
          <NavLink to="/admin/settings" className={({ isActive }) => `dg-nav-link ${isActive ? "active" : ""}`}>
            <i className="bi bi-sliders" /> Settings & Audit
          </NavLink>
        </nav>

        <div className="pt-3 border-top border-secondary-subtle">
          <Link to="/locker" className="dg-nav-link">
            <i className="bi bi-safe" /> Locker Terminal
          </Link>
          <Link to="/normal-portal" className="dg-nav-link">
            <i className="bi bi-person-plus" /> Normal Registration
          </Link>
          <Link to="/duress-portal" className="dg-nav-link">
            <i className="bi bi-incognito text-danger" /> Secret Registration
          </Link>
          <button onClick={handleLogout} className="btn btn-outline-danger btn-sm w-100 mt-2">
            <i className="bi bi-power me-1" /> Sign Out
          </button>
        </div>
      </aside>

      <main className="dg-main">
        <div className="mb-4">
          <h1 className="h4 fw-semibold text-white mb-0">{title}</h1>
          {subtitle && <small className="text-secondary">{subtitle}</small>}
        </div>
        {children}
      </main>
    </div>
  );
}

