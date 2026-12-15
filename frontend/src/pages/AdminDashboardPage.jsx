import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import AdminLayout from "../components/AdminLayout";
import { apiRequest, formatTimestamp } from "../services/api";
import { webSerial } from "../services/webSerial";

export default function AdminDashboardPage() {
  const navigate = useNavigate();
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [stats, setStats] = useState(null);
  const [backendOnline, setBackendOnline] = useState(true);

  useEffect(() => webSerial.subscribe(setSerialSnap), []);

  const load = async () => {
    const res = await apiRequest("/api/dashboard/stats", { authArea: "admin" });
    if (res.status === 401 || res.status === 403) {
      navigate("/admin/login");
      return;
    }
    if (!res.ok) {
      setBackendOnline(false);
      return;
    }
    setBackendOnline(true);
    setStats(res.data);
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 2500);
    return () => clearInterval(t);
  }, []);

  const usb = serialSnap.connected;
  const hasStats = Boolean(backendOnline && stats);
  const cards = [
    { label: "Registered Users", val: hasStats ? stats.total_users : (serialSnap.status.normal_slots?.length || 0), color: "text-white" },
    { label: "Normal Fingerprints", val: hasStats ? stats.total_normal_fingerprints : (serialSnap.status.normal_slots?.length || 0), color: "text-success" },
    { label: "Duress Fingerprints", val: hasStats ? stats.total_duress_fingerprints : (serialSnap.status.secret_slots?.length || 0), color: "text-danger" },
    { label: "Successful Accesses", val: hasStats ? stats.successful_locker_access : (serialSnap.status.counts?.normal || 0), color: "text-info" },
    { label: "Invalid Attempts", val: hasStats ? stats.invalid_fingerprint_attempts : (serialSnap.status.counts?.invalid || 0), color: "text-warning" },
    { label: "Total Duress Alerts", val: hasStats ? stats.total_duress_alerts : (serialSnap.status.counts?.secret || 0), color: "text-danger" },
  ];

  const sensorOk = usb ? serialSnap.status.sensor_connected : stats?.system_health?.sensor_status === "CONNECTED";
  const espOnline = usb ? true : stats?.system_health?.esp8266_status === "ONLINE";
  const lastScanEv = usb ? serialSnap.lastScanResult : null;

  return (
    <AdminLayout title="Security Operations Dashboard" subtitle="Real-time telemetry, enrollments, and silent duress monitoring">
      <div className="row g-3 mb-4">
        {cards.map((c) => (
          <div className="col-sm-6 col-lg-4 col-xl-2" key={c.label}>
            <div className="dg-stat-card h-100">
              <div className="small text-secondary text-uppercase" style={{ fontSize: "0.72rem" }}>{c.label}</div>
              <div className={`fs-2 fw-bold mt-1 ${c.color}`}>{c.val}</div>
            </div>
          </div>
        ))}
      </div>

      <div className="dg-card p-3 mb-4">
        <div className="d-flex flex-wrap justify-content-between align-items-center mb-3 gap-2">
          <h2 className="h6 text-white mb-0">Live System &amp; Hardware Health</h2>
          <div className="d-flex flex-wrap gap-2">
            {!usb ? (
              <button onClick={() => webSerial.connect()} className="btn btn-info btn-sm fw-semibold">
                <i className="bi bi-usb-plug me-1" /> Connect NodeMCU (USB)
              </button>
            ) : (
              <button onClick={() => webSerial.disconnect()} className="btn btn-outline-secondary btn-sm">
                <i className="bi bi-usb-symbol me-1" /> Disconnect USB
              </button>
            )}
            <Link to="/admin/devices" className="btn btn-outline-info btn-sm">Monitor Devices</Link>
            <Link to="/admin/incidents" className="btn btn-outline-danger btn-sm">
              Review Alerts ({hasStats ? (stats.new_duress_alerts ?? 0) : (serialSnap.incidents?.length || 0)})
            </Link>
          </div>
        </div>
        <div className="row g-2 small dg-mono">
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Fingerprint Sensor</div>
              <div className={sensorOk ? "text-success fw-bold" : "text-danger fw-bold"}>
                {sensorOk
                  ? "Connected"
                  : !usb && stats?.system_health?.sensor_status === "COMM_ERROR"
                  ? "Communication Error"
                  : "Disconnected"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">ESP8266 NodeMCU</div>
              <div className={espOnline ? "text-success fw-bold" : "text-danger fw-bold"}>
                {usb ? "Online (USB)" : espOnline ? "Online" : "Offline"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Wi-Fi / Transport</div>
              <div className={usb ? "text-info fw-bold" : stats?.system_health?.wifi_status === "CONNECTED" ? "text-success fw-bold" : "text-secondary fw-bold"}>
                {usb
                  ? "Offline USB Mode"
                  : stats?.system_health?.wifi_status === "CONNECTED"
                  ? `Connected (${stats?.system_health?.wifi_ssid || "LAN"})`
                  : "Disabled / Disconnected"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Backend Server</div>
              <div className={backendOnline ? "text-success fw-bold" : "text-secondary fw-bold"}>
                {backendOnline ? "Online" : usb ? "Offline (Not Needed)" : "Offline"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Storage / Database</div>
              <div className={(backendOnline && stats?.system_health?.database_status === "CONNECTED") || usb ? "text-success fw-bold" : "text-danger fw-bold"}>
                {backendOnline && stats?.system_health?.database_status === "CONNECTED" ? "PostgreSQL / SQLite Connected" : usb ? "EEPROM + Browser Storage" : "Offline / Error"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Locker State</div>
              <div className={(hasStats ? stats?.system_health?.locker_status === "UNLOCKED" : lastScanEv?.unlocked) ? "text-success fw-bold" : "text-info fw-bold"}>
                {(hasStats ? stats?.system_health?.locker_status === "UNLOCKED" : lastScanEv?.unlocked) ? "Unlocked" : "Locked"}
              </div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Last Heartbeat</div>
              <div className="text-light">{usb ? "Live USB Stream" : formatTimestamp(stats?.system_health?.last_heartbeat_at)}</div>
            </div>
          </div>
          <div className="col-md-3">
            <div className="p-2 rounded bg-black bg-opacity-25 border border-secondary-subtle">
              <div className="text-secondary">Last Fingerprint Scan</div>
              <div className="text-light">
                {hasStats && stats?.system_health?.last_scan_at
                  ? `${stats.system_health.last_scan_result} (${formatTimestamp(stats.system_health.last_scan_at)})`
                  : lastScanEv
                  ? `${lastScanEv.result} (${formatTimestamp(lastScanEv.created_at)})`
                  : "None yet"}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="dg-card p-3">
        <h2 className="h6 text-white mb-3">Latest Security Incidents</h2>
        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>Incident ID</th>
                <th>Device</th>
                <th>Location</th>
                <th>Status</th>
                <th>Timestamp</th>
              </tr>
            </thead>
            <tbody>
              {!stats?.latest_incidents?.length ? (
                <tr><td colSpan="5" className="text-center text-secondary py-4">No duress incidents recorded.</td></tr>
              ) : (
                stats.latest_incidents.map((inc) => (
                  <tr key={inc.id}>
                    <td className="dg-mono text-danger">{inc.incident_code}</td>
                    <td className="dg-mono small">{inc.device_id}</td>
                    <td className="small">
                      {inc.maps_url ? (
                        <a href={inc.maps_url} target="_blank" rel="noreferrer" className="text-info">
                          {inc.latitude.toFixed(4)}, {inc.longitude.toFixed(4)}
                        </a>
                      ) : (
                        <span className="text-secondary">LOCATION UNAVAILABLE</span>
                      )}
                    </td>
                    <td><span className={`badge ${inc.review_status === "NEW" ? "dg-badge-duress" : "dg-badge-normal"}`}>{inc.review_status}</span></td>
                    <td className="small text-secondary">{formatTimestamp(inc.created_at)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </AdminLayout>
  );
}

