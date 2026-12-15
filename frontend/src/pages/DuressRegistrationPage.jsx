import React, { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiRequest, formatTimestamp } from "../services/api";
import { webSerial } from "../services/webSerial";

export default function DuressRegistrationPage() {
  const navigate = useNavigate();
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [slots, setSlots] = useState({ capacity: 300, occupied_slots: [], available_slots: [], live_status: null });
  const [fingerprints, setFingerprints] = useState([]);
  const [internalId, setInternalId] = useState("");
  const [selectedSlot, setSelectedSlot] = useState("1");
  const [job, setJob] = useState(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [pendingAlias, setPendingAlias] = useState("Secret Alias");
  const lastEnrollTsRef = useRef(0);
  const pendingAliasRef = useRef("Secret Alias");
  const backendOccRef = useRef([]);

  const loadAll = async () => {
    const [sRes, fRes] = await Promise.all([
      apiRequest("/api/duress/slots", { authArea: "duress" }),
      apiRequest("/api/duress/fingerprints", { authArea: "duress" }),
    ]);
    if (sRes.status === 401 || sRes.status === 403) {
      navigate("/duress-login");
      return;
    }
    if (sRes.ok) {
      backendOccRef.current = sRes.data.occupied_slots || [];
      const curSnap = webSerial.getSnapshot();
      const mergedOcc = Array.from(
        new Set([...(sRes.data.occupied_slots || []), ...(curSnap.connected ? curSnap.status.occupied || [] : [])])
      ).sort((a, b) => a - b);
      const cap = curSnap.connected ? curSnap.status.capacity || sRes.data.capacity || 300 : sRes.data.capacity || 300;
      const occSet = new Set(mergedOcc);
      const avail = [];
      for (let i = 1; i <= cap; i++) {
        if (!occSet.has(i)) avail.push(i);
      }
      setSlots({ ...sRes.data, capacity: cap, occupied_slots: mergedOcc, available_slots: avail });
      if (avail.length) {
        setSelectedSlot((prev) => (avail.includes(Number(prev)) ? prev : String(avail[0])));
      }
    }
    if (fRes.ok) setFingerprints(fRes.data.fingerprints || []);
  };

  useEffect(() => {
    const unsub = webSerial.subscribe((snap) => {
      console.debug("[DuoGuard React] Event received by React (DuressReg):", snap.deviceState);
      setSerialSnap(snap);
      if (snap.connected) {
        const cap = snap.status.capacity || 300;
        const occ = Array.from(new Set([...(backendOccRef.current || []), ...(snap.status.occupied || [])])).sort(
          (a, b) => a - b
        );
        const occSet = new Set(occ);
        const avail = [];
        for (let i = 1; i <= cap; i++) {
          if (!occSet.has(i)) avail.push(i);
        }
        setSlots((prev) => ({ ...prev, capacity: cap, occupied_slots: occ, available_slots: avail, usb: true }));
        if (avail.length) {
          setSelectedSlot((prev) => (avail.includes(Number(prev)) ? prev : String(avail[0])));
        }
        if (snap.enrollResult && snap.enrollResult.role === "SECRET" && snap.enrollResult.ts !== lastEnrollTsRef.current) {
          lastEnrollTsRef.current = snap.enrollResult.ts;
          if (snap.enrollResult.ok) {
            const label = pendingAliasRef.current || pendingAlias || `Secret #${snap.enrollResult.finger_id}`;
            webSerial.setSlotName(snap.enrollResult.finger_id, label);
            apiRequest("/api/duress/usb-register", {
              method: "POST",
              authArea: "duress",
              body: {
                device_id: "duoguard-locker-01",
                finger_id: snap.enrollResult.finger_id,
                internal_identifier: label,
              },
            }).then((regRes) => {
              if (regRes.ok) {
                setMsg(`Secret fingerprint #${snap.enrollResult.finger_id} enrolled in AS608 & saved to protected database.`);
                loadAll();
              } else {
                setMsg(snap.enrollResult.message || `Secret fingerprint #${snap.enrollResult.finger_id} stored on sensor.`);
              }
            });
            setErr("");
          } else {
            setErr(snap.enrollResult.error || "Secret enrollment failed.");
          }
        }
      }
    });
    return unsub;
  }, [pendingAlias]);

  useEffect(() => {
    loadAll();
    const timer = setInterval(() => {
      loadAll();
    }, 5000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!job || (job.status !== "PENDING" && job.status !== "IN_PROGRESS")) return;
    const timer = setInterval(async () => {
      const res = await apiRequest(`/api/duress/enroll/${job.job_id}`, { authArea: "duress" });
      if (res.ok && res.data.job) {
        setJob(res.data.job);
        if (res.data.job.status === "COMPLETED") {
          setMsg(`Secret fingerprint slot #${res.data.job.finger_id} enrolled & verified!`);
          loadAll();
        } else if (res.data.job.status === "FAILED") {
          setErr(res.data.job.error_message || "Secret enrollment failed.");
        }
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [job]);

  const handleEnroll = async (e) => {
    e.preventDefault();
    setErr("");
    setMsg("");
    if (serialSnap.connected) {
      const slot = parseInt(selectedSlot, 10) || 0;
      const chosenAlias = internalId.trim() || `Secret #${slot}`;
      pendingAliasRef.current = chosenAlias;
      setPendingAlias(chosenAlias);
      setInternalId("");
      await webSerial.sendCommand(`ENROLL_SECRET:${slot}`);
      return;
    }
    const res = await apiRequest("/api/duress/enroll", {
      method: "POST",
      authArea: "duress",
      body: {
        internal_identifier: internalId,
        finger_id: parseInt(selectedSlot, 10),
      },
    });
    if (!res.ok) {
      setErr(res.data.error || "Could not create secret enrollment job.");
      return;
    }
    setInternalId("");
    setJob(res.data.job);
  };

  const handleUsbAssignExisting = async (slotId, role) => {
    await webSerial.sendCommand(`SET_ROLE:${slotId}:${role}`);
    if (role === "SECRET") {
      const label = internalId.trim() || `Secret #${slotId}`;
      webSerial.setSlotName(slotId, label);
      await apiRequest("/api/duress/usb-register", {
        method: "POST",
        authArea: "duress",
        body: {
          device_id: "duoguard-locker-01",
          finger_id: slotId,
          internal_identifier: label,
        },
      });
      loadAll();
    }
    setMsg(`Updated slot #${slotId} role to ${role}.`);
  };

  const handleToggle = async (fp, nextStatus) => {
    if (nextStatus === "REMOVED" && !window.confirm(`Remove secret fingerprint slot #${fp.finger_id}?`)) return;
    const res = await apiRequest(`/api/duress/fingerprints/${fp.id}`, {
      method: "PATCH",
      authArea: "duress",
      body: { status: nextStatus },
    });
    if (res.ok) {
      if (serialSnap.connected) {
        await webSerial.sendCommand(`SET_ROLE:${fp.finger_id}:${nextStatus === "ACTIVE" ? "SECRET" : "NONE"}`);
      }
      loadAll();
    }
  };

  const usbSecretSlots = serialSnap.status.secret_slots || [];
  const cloudLive = slots.live_status;
  const cloudOnline = Boolean(cloudLive?.device_online && cloudLive?.sensor_status === "CONNECTED");

  return (
    <div className="container py-4">
      <div className="d-flex flex-wrap justify-content-between align-items-center mb-4 gap-2">
        <div>
          <h1 className="h4 text-white fw-bold mb-0">
            <i className="bi bi-incognito text-danger me-2" />
            Secret Fingerprint Registration
          </h1>
          <small className="text-secondary">Covert duress fingerprints — never unlock the locker</small>
        </div>
        <div className="d-flex flex-wrap gap-2">
          {!serialSnap.connected ? (
            <button onClick={() => webSerial.connect()} className="btn btn-info btn-sm fw-semibold">
              <i className="bi bi-usb-plug me-1" /> Connect NodeMCU (USB)
            </button>
          ) : (
            <button onClick={() => webSerial.disconnect()} className="btn btn-outline-secondary btn-sm">
              <i className="bi bi-usb-symbol me-1" /> Disconnect USB
            </button>
          )}
          <Link to="/" className="btn btn-outline-secondary btn-sm">Home</Link>
          <Link to="/locker" className="btn btn-outline-info btn-sm">Locker Scan</Link>
        </div>
      </div>

      <div className={`alert ${(serialSnap.connected && serialSnap.status.sensor_connected) || cloudOnline ? "alert-success" : "alert-warning"} py-2 small`}>
        {serialSnap.connected ? (
          <>
            <strong>USB Connected ({serialSnap.deviceState}):</strong> {serialSnap.deviceMessage} |{" "}
            Capacity: {slots.capacity} | Occupied: {slots.occupied_slots?.length || 0}
          </>
        ) : cloudOnline ? (
          <>
            <strong>Hardware Bridge Online:</strong> {cloudLive.sensor_detail || "AS608 Connected & Ready"} |{" "}
            Capacity: {slots.capacity} | Occupied: {slots.occupied_slots?.length || 0}
          </>
        ) : (
          <>
            <strong>Hardware Bridge Offline:</strong> Start <code>start_hardware_bridge.bat</code> on your laptop (with Render{" "}
            <code>DEFAULT_DEVICE_SECRET</code> matching <code>.env</code>) before clicking Enroll Secret.
          </>
        )}
      </div>

      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {err && <div className="alert alert-danger py-2">{err}</div>}

      <div className="dg-card p-4 mb-4 border-danger-subtle">
        <div className="d-flex justify-content-between align-items-center mb-3">
          <h2 className="h6 text-danger text-uppercase mb-0">Register Secret Fingerprint (2 Scans)</h2>
          <span className="badge text-bg-dark border border-danger-subtle dg-mono">
            Capacity: {slots.capacity} | Occupied: {slots.occupied_slots?.length || 0}
          </span>
        </div>

        <form onSubmit={handleEnroll} className="row g-2 align-items-end">
          <div className="col-md-5">
            <label className="form-label small text-secondary">Internal Identifier / Alias</label>
            <input
              className="form-control dg-input"
              placeholder="e.g. Operator-Left-Ring-Secret"
              value={internalId}
              onChange={(e) => setInternalId(e.target.value)}
              required={!serialSnap.connected}
            />
          </div>
          <div className="col-md-4">
            <label className="form-label small text-secondary">Available Unused Slot ID</label>
            <select className="form-select dg-select" value={selectedSlot} onChange={(e) => setSelectedSlot(e.target.value)} required>
              {slots.available_slots?.slice(0, 40).map((s) => (
                <option key={s} value={s}>Slot #{s} (Available)</option>
              ))}
            </select>
          </div>
          <div className="col-md-3">
            <button className="btn btn-danger w-100 fw-semibold">Enroll Secret (2 Scans)</button>
          </div>
        </form>

        {serialSnap.enrollProgress && serialSnap.enrollProgress.role === "SECRET" && (
          <div className="mt-3 p-3 rounded bg-black bg-opacity-25 border border-danger-subtle small">
            <div><strong>Slot #{serialSnap.enrollProgress.finger_id}</strong> — <span className="text-warning">{serialSnap.deviceState}</span></div>
            <div className="text-light mt-1">{serialSnap.enrollProgress.message}</div>
          </div>
        )}

        {job && !serialSnap.connected && (
          <div className="mt-3 p-3 rounded bg-black bg-opacity-25 border border-danger-subtle small">
            <div><strong>Job:</strong> <code>{job.job_id}</code> | <strong>Slot:</strong> #{job.finger_id} | <strong>Step:</strong> <span className="text-warning">{job.progress_step || job.status}</span></div>
            <div className="text-light mt-1">{job.progress_message || "Place finger twice on the AS608 sensor."}</div>
          </div>
        )}

        <div className="mt-3 small text-secondary">
          Existing Sensor Slots:{" "}
          {slots.occupied_slots?.length
            ? slots.occupied_slots.map((s) => (
                <span key={s} className="badge bg-secondary me-1">
                  #{s}
                  {serialSnap.connected && !usbSecretSlots.includes(s) && !(serialSnap.status.normal_slots || []).includes(s) && (
                    <button
                      type="button"
                      onClick={() => handleUsbAssignExisting(s, "SECRET")}
                      className="btn btn-link btn-sm text-danger p-0 ms-1 text-decoration-none"
                      title="Mark existing sensor slot as SECRET"
                    >
                      +Secret
                    </button>
                  )}
                </span>
              ))
            : "None"}
        </div>
      </div>

      <div className="dg-card p-3">
        <h2 className="h6 text-white mb-3">Protected Secret Fingerprint Records</h2>
        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>Internal Identifier</th>
                <th>Fingerprint ID</th>
                <th>Classification</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {fingerprints.length > 0 ? (
                fingerprints.map((fp) => (
                  <tr key={fp.id}>
                    <td>{fp.internal_identifier} <small className="text-secondary">{formatTimestamp(fp.enrolled_at)}</small></td>
                    <td className="dg-mono text-danger">#{fp.finger_id}</td>
                    <td><span className="badge dg-badge-duress">DURESS</span></td>
                    <td><span className={`badge ${fp.status === "ACTIVE" ? "dg-badge-duress" : "dg-badge-unknown"}`}>{fp.status}</span></td>
                    <td className="d-flex gap-2">
                      <button onClick={() => handleToggle(fp, fp.status === "ACTIVE" ? "DISABLED" : "ACTIVE")} className="btn btn-outline-warning btn-sm">
                        {fp.status === "ACTIVE" ? "Disable" : "Enable"}
                      </button>
                      <button onClick={() => handleToggle(fp, "REMOVED")} className="btn btn-outline-danger btn-sm">
                        Remove
                      </button>
                    </td>
                  </tr>
                ))
              ) : serialSnap.connected && usbSecretSlots.length > 0 ? (
                usbSecretSlots.map((sid) => (
                  <tr key={sid}>
                    <td>{serialSnap.slotNames[String(sid)] || `Secret Slot #${sid}`}</td>
                    <td className="dg-mono text-danger">#{sid}</td>
                    <td><span className="badge dg-badge-duress">SECRET</span></td>
                    <td><span className="badge dg-badge-duress">ACTIVE (USB)</span></td>
                    <td>
                      <button onClick={() => handleUsbAssignExisting(sid, "NONE")} className="btn btn-outline-danger btn-sm">
                        Unassign
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr><td colSpan="5" className="text-center text-secondary py-4">No secret duress fingerprints registered yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
