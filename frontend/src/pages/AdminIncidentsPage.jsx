import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import AdminLayout from "../components/AdminLayout";
import { apiRequest, formatTimestamp } from "../services/api";
import { webSerial } from "../services/webSerial";

export default function AdminIncidentsPage() {
  const navigate = useNavigate();
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [category, setCategory] = useState("all");
  const [incidents, setIncidents] = useState([]);
  const [noteById, setNoteById] = useState({});

  useEffect(() => webSerial.subscribe(setSerialSnap), []);

  const load = async (cat = category) => {
    const res = await apiRequest(`/api/incidents?category=${encodeURIComponent(cat)}`, { authArea: "admin" });
    if (res.status === 401 || res.status === 403) {
      navigate("/admin/login");
      return;
    }
    if (res.ok) {
      setIncidents(res.data.incidents || []);
    } else {
      setIncidents(serialSnap.incidents || []);
    }
  };

  useEffect(() => {
    load(category);
  }, [category, serialSnap.incidents]);

  const markReviewed = async (id) => {
    const res = await apiRequest(`/api/incidents/${id}/review`, {
      method: "POST",
      authArea: "admin",
      body: { note: noteById[id] || "Reviewed by administrator." },
    });
    if (res.ok) load(category);
  };

  return (
    <AdminLayout title="Duress Alert Management" subtitle="Verified location coordinates, SMS/Email delivery status, and incident review">
      <div className="btn-group mb-4">
        {[
          { key: "new", label: "New Alerts" },
          { key: "reviewed", label: "Reviewed Alerts" },
          { key: "all", label: "All Alerts" },
        ].map((t) => (
          <button
            key={t.key}
            onClick={() => setCategory(t.key)}
            className={`btn btn-sm ${category === t.key ? "btn-danger" : "btn-outline-info"}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div className="dg-card p-3">
        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>Incident ID</th>
                <th>Date & Time</th>
                <th>Device</th>
                <th>Coordinates & Map</th>
                <th>SMS</th>
                <th>Email</th>
                <th>Status</th>
                <th>Review Action</th>
              </tr>
            </thead>
            <tbody>
              {incidents.length === 0 ? (
                <tr><td colSpan="8" className="text-center text-secondary py-4">No duress incidents in this category.</td></tr>
              ) : (
                incidents.map((inc) => (
                  <tr key={inc.id}>
                    <td className="dg-mono text-danger fw-semibold">{inc.incident_code}</td>
                    <td className="small text-secondary">{formatTimestamp(inc.created_at)}</td>
                    <td className="small">{inc.device_name}</td>
                    <td className="small">
                      {inc.maps_url ? (
                        <div>
                          <div className="dg-mono">{inc.latitude.toFixed(5)}, {inc.longitude.toFixed(5)}</div>
                          <a href={inc.maps_url} target="_blank" rel="noreferrer" className="text-info">
                            Open Google Maps <i className="bi bi-box-arrow-up-right" />
                          </a>
                          <div className="text-secondary" style={{ fontSize: "0.72rem" }}>Source: {inc.location_source}</div>
                        </div>
                      ) : (
                        <span className="text-warning">LOCATION UNAVAILABLE</span>
                      )}
                    </td>
                    <td>
                      <span className={`badge ${inc.sms_status === "DELIVERED" ? "dg-badge-normal" : "dg-badge-duress"}`}>{inc.sms_status}</span>
                      {inc.sms_detail && <div className="text-secondary" style={{ fontSize: "0.7rem" }}>{inc.sms_detail}</div>}
                    </td>
                    <td>
                      <span className={`badge ${inc.email_status === "DELIVERED" ? "dg-badge-normal" : "dg-badge-duress"}`}>{inc.email_status}</span>
                      {inc.email_detail && <div className="text-secondary" style={{ fontSize: "0.7rem" }}>{inc.email_detail}</div>}
                    </td>
                    <td>
                      <span className={`badge ${inc.review_status === "NEW" ? "dg-badge-duress" : "dg-badge-normal"}`}>{inc.review_status}</span>
                      {inc.review_note && <div className="text-secondary small mt-1">{inc.review_note}</div>}
                    </td>
                    <td>
                      {inc.review_status === "NEW" ? (
                        <div className="d-flex gap-1">
                          <input
                            className="form-control form-control-sm dg-input"
                            placeholder="Note..."
                            value={noteById[inc.id] || ""}
                            onChange={(e) => setNoteById({ ...noteById, [inc.id]: e.target.value })}
                          />
                          <button onClick={() => markReviewed(inc.id)} className="btn btn-sm btn-outline-success">
                            Review
                          </button>
                        </div>
                      ) : (
                        <small className="text-secondary">By {inc.reviewed_by}</small>
                      )}
                    </td>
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

