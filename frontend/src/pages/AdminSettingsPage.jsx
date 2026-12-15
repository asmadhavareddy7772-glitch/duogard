import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import AdminLayout from "../components/AdminLayout";
import { apiRequest, formatTimestamp, getToken } from "../services/api";

export default function AdminSettingsPage() {
  const navigate = useNavigate();
  const [form, setForm] = useState({
    alert_sms_to: "+919441282219",
    alert_email_to: "resivedalertinformation@gmail.com",
    sms_alerts_enabled: "true",
    email_alerts_enabled: "true",
    duress_cooldown_seconds: "30",
    challenge_ttl_seconds: "60",
    site_latitude: "",
    site_longitude: "",
    site_location_label: "",
  });
  const [providers, setProviders] = useState({ sms_configured: false, sms_provider: "twilio", smtp_configured: false });
  const [testResult, setTestResult] = useState(null);
  const [testingAlerts, setTestingAlerts] = useState(false);
  const [auditLogs, setAuditLogs] = useState([]);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = async () => {
    const [sRes, aRes] = await Promise.all([
      apiRequest("/api/settings", { authArea: "admin" }),
      apiRequest("/api/audit-logs?limit=40", { authArea: "admin" }),
    ]);
    if (sRes.status === 401 || sRes.status === 403) {
      navigate("/admin/login");
      return;
    }
    if (sRes.ok) {
      const s = sRes.data.settings || {};
      const l = sRes.data.location || {};
      setForm({
        alert_sms_to: s.alert_sms_to || "+919441282219",
        alert_email_to: s.alert_email_to || "resivedalertinformation@gmail.com",
        sms_alerts_enabled: s.sms_alerts_enabled || "true",
        email_alerts_enabled: s.email_alerts_enabled || "true",
        duress_cooldown_seconds: s.duress_cooldown_seconds || "30",
        challenge_ttl_seconds: s.challenge_ttl_seconds || "60",
        site_latitude: l.site_latitude ?? "",
        site_longitude: l.site_longitude ?? "",
        site_location_label: l.site_location_label || "",
      });
      setProviders(sRes.data.providers || {});
    }
    if (aRes.ok) setAuditLogs(aRes.data.audit_logs || []);
  };

  useEffect(() => {
    load();
  }, []);

  const handleSave = async (e) => {
    e.preventDefault();
    setMsg("");
    setErr("");
    const res = await apiRequest("/api/settings", {
      method: "PUT",
      authArea: "admin",
      body: form,
    });
    if (res.ok) {
      setMsg("Settings & verified fixed installation location saved.");
      load();
    } else {
      setErr(res.data.error || "Could not update settings.");
    }
  };

  const handleTestAlerts = async () => {
    setTestingAlerts(true);
    setTestResult(null);
    const res = await apiRequest("/api/settings/test-alerts", {
      method: "POST",
      authArea: "admin",
      timeoutMs: 25000,
    });
    setTestingAlerts(false);
    if (res.ok) {
      setTestResult(res.data);
      load();
    } else {
      setErr(res.data.error || "Alert test request failed.");
    }
  };

  return (
    <AdminLayout title="System Settings & Audit Logs" subtitle="Alert recipients, verified locker coordinates, and security audit trail">
      <div className="row g-4 mb-4">
        <div className="col-lg-6">
          <div className="dg-card p-4">
            <h2 className="h6 text-info text-uppercase mb-3">Alert & Location Configuration</h2>
            {msg && <div className="alert alert-success py-2 small">{msg}</div>}
            {err && <div className="alert alert-danger py-2 small">{err}</div>}

            <div className="d-flex flex-wrap align-items-center gap-2 mb-3">
              <span className={`badge ${providers.sms_configured ? "dg-badge-normal" : "dg-badge-unknown"}`}>
                SMS ({providers.sms_provider}): {providers.sms_configured ? "Configured" : "Set creds in Render Env"}
              </span>
              <span className={`badge ${providers.smtp_configured ? "dg-badge-normal" : "dg-badge-unknown"}`}>
                SMTP Email: {providers.smtp_configured ? "Configured" : "Set creds in Render Env"}
              </span>
              <button type="button" onClick={handleTestAlerts} disabled={testingAlerts} className="btn btn-outline-info btn-sm ms-auto">
                {testingAlerts ? "Testing..." : "Test SMS & Email Now"}
              </button>
            </div>

            {testResult && (
              <div className="alert alert-dark border border-info-subtle py-2 small dg-mono mb-3">
                <div>
                  <strong>SMS:</strong>{" "}
                  <span className={testResult.sms?.status === "DELIVERED" ? "text-success" : "text-danger"}>
                    {testResult.sms?.status}
                  </span>{" "}
                  — {testResult.sms?.detail}
                </div>
                <div className="mt-1">
                  <strong>Email:</strong>{" "}
                  <span className={testResult.email?.status === "DELIVERED" ? "text-success" : "text-danger"}>
                    {testResult.email?.status}
                  </span>{" "}
                  — {testResult.email?.detail}
                </div>
              </div>
            )}

            <form onSubmit={handleSave} className="d-grid gap-2">
              <label className="small text-secondary">Alert SMS Recipient</label>
              <input className="form-control dg-input" value={form.alert_sms_to} onChange={(e) => setForm({ ...form, alert_sms_to: e.target.value })} />

              <label className="small text-secondary mt-1">Alert Email Recipient</label>
              <input className="form-control dg-input" value={form.alert_email_to} onChange={(e) => setForm({ ...form, alert_email_to: e.target.value })} />

              <div className="row g-2 mt-1">
                <div className="col-6">
                  <label className="small text-secondary">Fixed Latitude (optional)</label>
                  <input className="form-control dg-input" placeholder="e.g. 17.385044" value={form.site_latitude} onChange={(e) => setForm({ ...form, site_latitude: e.target.value })} />
                </div>
                <div className="col-6">
                  <label className="small text-secondary">Fixed Longitude (optional)</label>
                  <input className="form-control dg-input" placeholder="e.g. 78.486671" value={form.site_longitude} onChange={(e) => setForm({ ...form, site_longitude: e.target.value })} />
                </div>
              </div>

              <label className="small text-secondary mt-1">Installation Site Label</label>
              <input className="form-control dg-input" placeholder="e.g. Lab Block B - Locker 01" value={form.site_location_label} onChange={(e) => setForm({ ...form, site_location_label: e.target.value })} />

              <div className="row g-2 mt-1">
                <div className="col-6">
                  <label className="small text-secondary">Duress Cooldown (s)</label>
                  <input type="number" className="form-control dg-input" value={form.duress_cooldown_seconds} onChange={(e) => setForm({ ...form, duress_cooldown_seconds: e.target.value })} />
                </div>
                <div className="col-6">
                  <label className="small text-secondary">Challenge TTL (s)</label>
                  <input type="number" className="form-control dg-input" value={form.challenge_ttl_seconds} onChange={(e) => setForm({ ...form, challenge_ttl_seconds: e.target.value })} />
                </div>
              </div>

              <button className="btn btn-primary mt-3">Save Settings</button>
            </form>
          </div>
        </div>

        <div className="col-lg-6">
          <div className="dg-card p-3 h-100">
            <h2 className="h6 text-white mb-3">Recent Security Audit Logs</h2>
            <div className="table-responsive" style={{ maxHeight: "460px" }}>
              <table className="table table-dark table-sm align-middle mb-0">
                <thead>
                  <tr>
                    <th>Actor</th>
                    <th>Action</th>
                    <th>Target</th>
                    <th>Time</th>
                  </tr>
                </thead>
                <tbody>
                  {auditLogs.map((l) => (
                    <tr key={l.id}>
                      <td className="dg-mono small">{l.actor_id}</td>
                      <td className="dg-mono small text-info">{l.action}</td>
                      <td className="small text-secondary">{l.target}</td>
                      <td className="small text-secondary">{formatTimestamp(l.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>
    </AdminLayout>
  );
}

