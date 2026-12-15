import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import AdminLayout from "../components/AdminLayout";
import { apiRequest, formatTimestamp } from "../services/api";
import { webSerial } from "../services/webSerial";

const FILTERS = [
  { key: "all", label: "All Events" },
  { key: "normal", label: "Successful Normal Access" },
  { key: "invalid", label: "Invalid Fingerprints" },
  { key: "denied", label: "Denied Access" },
  { key: "duress", label: "Duress Events" },
];

export default function AdminHistoryPage() {
  const navigate = useNavigate();
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [filter, setFilter] = useState("all");
  const [search, setSearch] = useState("");
  const [events, setEvents] = useState([]);

  useEffect(() => webSerial.subscribe(setSerialSnap), []);

  const load = async (f = filter, q = search) => {
    const params = new URLSearchParams({ filter: f });
    if (q.trim()) params.set("search", q.trim());
    const res = await apiRequest(`/api/events?${params.toString()}`, { authArea: "admin" });
    if (res.status === 401 || res.status === 403) {
      navigate("/admin/login");
      return;
    }
    if (res.ok) {
      setEvents(res.data.events || []);
    } else {
      const offline = serialSnap.events || [];
      setEvents(
        offline.filter((ev) => {
          if (f === "normal" && ev.auth_type !== "NORMAL") return false;
          if (f === "invalid" && ev.result !== "INVALID_FINGERPRINT") return false;
          if (f === "denied" && ev.lock_authorized) return false;
          if (f === "duress" && ev.auth_type !== "DURESS") return false;
          if (q.trim() && !JSON.stringify(ev).toLowerCase().includes(q.trim().toLowerCase())) return false;
          return true;
        })
      );
    }
  };

  useEffect(() => {
    load(filter, search);
  }, [filter, serialSnap.events]);

  return (
    <AdminLayout title="Authentication History" subtitle="Filter normal unlocks, invalid attempts, denials, and duress logs">
      <div className="dg-card p-3 mb-4 d-flex flex-wrap justify-content-between align-items-center gap-3">
        <div className="btn-group flex-wrap">
          {FILTERS.map((f) => (
            <button
              key={f.key}
              onClick={() => setFilter(f.key)}
              className={`btn btn-sm ${filter === f.key ? "btn-primary" : "btn-outline-info"}`}
            >
              {f.label}
            </button>
          ))}
        </div>
        <form
          className="d-flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            load(filter, search);
          }}
        >
          <input
            className="form-control form-control-sm dg-input"
            placeholder="Search user, challenge, device..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <button className="btn btn-sm btn-outline-info">Search</button>
        </form>
      </div>

      <div className="dg-card p-3">
        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>Date & Time</th>
                <th>User Identifier</th>
                <th>Fingerprint ID</th>
                <th>Auth Type</th>
                <th>Result</th>
                <th>Device</th>
              </tr>
            </thead>
            <tbody>
              {events.length === 0 ? (
                <tr><td colSpan="6" className="text-center text-secondary py-4">No matching events.</td></tr>
              ) : (
                events.map((ev) => (
                  <tr key={ev.id}>
                    <td className="small text-secondary">{formatTimestamp(ev.created_at)}</td>
                    <td>{ev.user_identifier}</td>
                    <td className="dg-mono text-info">{ev.finger_id === -1 ? "N/A" : `#${ev.finger_id}`}</td>
                    <td>
                      <span className={`badge ${ev.auth_type === "NORMAL" ? "dg-badge-normal" : ev.auth_type === "DURESS" ? "dg-badge-duress" : "dg-badge-unknown"}`}>
                        {ev.auth_type}
                      </span>
                    </td>
                    <td className="dg-mono small">{ev.result}</td>
                    <td className="small">{ev.device_name}</td>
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

