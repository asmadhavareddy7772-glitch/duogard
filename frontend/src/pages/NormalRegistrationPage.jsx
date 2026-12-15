import React, { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiRequest, formatTimestamp } from "../services/api";
import { webSerial } from "../services/webSerial";

export default function NormalRegistrationPage() {
  const navigate = useNavigate();
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [users, setUsers] = useState([]);
  const [slots, setSlots] = useState({ capacity: 300, occupied_slots: [], available_slots: [], live_status: null });
  const [fingerprints, setFingerprints] = useState([]);
  const [fullName, setFullName] = useState("");
  const [userCode, setUserCode] = useState("");
  const [department, setDepartment] = useState("");
  const [selectedUserId, setSelectedUserId] = useState("");
  const [selectedSlot, setSelectedSlot] = useState("1");
  const [job, setJob] = useState(null);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [pendingName, setPendingName] = useState("User");
  const lastEnrollTsRef = useRef(0);
  const pendingEnrollRef = useRef({ userId: null, fullName: "", userCode: "", department: "" });
  const backendOccRef = useRef([]);

  const loadAll = async () => {
    const [uRes, sRes, fRes] = await Promise.all([
      apiRequest("/api/normal/users", { authArea: "normal" }),
      apiRequest("/api/normal/slots", { authArea: "normal" }),
      apiRequest("/api/normal/fingerprints", { authArea: "normal" }),
    ]);
    if (uRes.status === 401 || uRes.status === 403) {
      navigate("/registrar/normal-login");
      return;
    }
    if (uRes.ok) {
      setUsers(uRes.data.users || []);
      if (!selectedUserId && uRes.data.users?.length) setSelectedUserId(String(uRes.data.users[0].id));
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
      console.debug("[DuoGuard React] Event received by React (NormalReg):", snap.deviceState);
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
        if (snap.enrollResult && snap.enrollResult.role === "NORMAL" && snap.enrollResult.ts !== lastEnrollTsRef.current) {
          lastEnrollTsRef.current = snap.enrollResult.ts;
          if (snap.enrollResult.ok) {
            const meta = pendingEnrollRef.current;
            const label = meta.fullName || pendingName || `User #${snap.enrollResult.finger_id}`;
            webSerial.setSlotName(snap.enrollResult.finger_id, label);
            apiRequest("/api/normal/usb-register", {
              method: "POST",
              authArea: "normal",
              body: {
                device_id: "duoguard-locker-01",
                finger_id: snap.enrollResult.finger_id,
                user_id: meta.userId || undefined,
                full_name: label,
                user_code: meta.userCode || "",
                department: meta.department || "",
              },
            }).then((regRes) => {
              if (regRes.ok) {
                setMsg(`Normal fingerprint #${snap.enrollResult.finger_id} enrolled in AS608 & saved to database.`);
                loadAll();
              } else {
                setMsg(snap.enrollResult.message || `Normal fingerprint #${snap.enrollResult.finger_id} saved on sensor.`);
              }
            });
            setErr("");
          } else {
            setErr(snap.enrollResult.error || "Enrollment failed.");
          }
        }
      }
    });
    return unsub;
  }, [pendingName]);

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
      const res = await apiRequest(`/api/normal/enroll/${job.job_id}`, { authArea: "normal" });
      if (res.ok && res.data.job) {
        setJob(res.data.job);
        if (res.data.job.status === "COMPLETED") {
          setMsg(`Normal fingerprint slot #${res.data.job.finger_id} enrolled & verified!`);
          loadAll();
        } else if (res.data.job.status === "FAILED") {
          setErr(res.data.job.error_message || "Enrollment failed.");
        }
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [job]);

  const handleAddUser = async (e) => {
    e.preventDefault();
    setErr("");
    setMsg("");
    if (serialSnap.connected) {
      setPendingName(fullName.trim());
      setMsg(`User '${fullName.trim()}' selected for next USB enrollment.`);
      setFullName("");
      return;
    }
    const res = await apiRequest("/api/normal/users", {
      method: "POST",
      authArea: "normal",
      body: { full_name: fullName, user_code: userCode, department },
    });
    if (!res.ok) {
      setErr(res.data.error || "Could not create user.");
      return;
    }
    setFullName("");
    setUserCode("");
    setDepartment("");
    setSelectedUserId(String(res.data.user.id));
    setMsg(`User '${res.data.user.full_name}' added.`);
    loadAll();
  };

  const handleStartEnroll = async (e) => {
    e.preventDefault();
    setErr("");
    setMsg("");
    if (serialSnap.connected) {
      const slot = parseInt(selectedSlot, 10) || 0;
      const selUser = users.find((u) => String(u.id) === String(selectedUserId));
      const chosenName = fullName.trim() || selUser?.full_name || pendingName || `User #${slot}`;
      pendingEnrollRef.current = {
        userId: selUser ? selUser.id : null,
        fullName: chosenName,
        userCode,
        department,
      };
      setPendingName(chosenName);
      await webSerial.sendCommand(`ENROLL_NORMAL:${slot}`);
      return;
    }

    let targetUserId = parseInt(selectedUserId, 10);
    if (!targetUserId) {
      const typedName = fullName.trim();
      if (!typedName) {
        setErr("Select an existing user or enter a New User Name first.");
        return;
      }
      const userRes = await apiRequest("/api/normal/users", {
        method: "POST",
        authArea: "normal",
        body: { full_name: typedName, user_code: userCode, department },
      });
      if (!userRes.ok) {
        setErr(userRes.data.error || "Could not create user.");
        return;
      }
      targetUserId = userRes.data.user.id;
      setSelectedUserId(String(targetUserId));
      setFullName("");
      setUserCode("");
      setDepartment("");
      loadAll();
    }

    const res = await apiRequest("/api/normal/enroll", {
      method: "POST",
      authArea: "normal",
      body: {
        user_id: targetUserId,
        finger_id: parseInt(selectedSlot, 10),
      },
    });
    if (!res.ok) {
      setErr(res.data.error || "Could not start enrollment.");
      return;
    }
    setJob(res.data.job);
  };

  const handleUsbAssignExisting = async (slotId, role) => {
    await webSerial.sendCommand(`SET_ROLE:${slotId}:${role}`);
    if (role === "NORMAL") {
      const selUser = users.find((u) => String(u.id) === String(selectedUserId));
      const label = fullName.trim() || selUser?.full_name || `User #${slotId}`;
      webSerial.setSlotName(slotId, label);
      await apiRequest("/api/normal/usb-register", {
        method: "POST",
        authArea: "normal",
        body: {
          device_id: "duoguard-locker-01",
          finger_id: slotId,
          user_id: selUser ? selUser.id : undefined,
          full_name: label,
        },
      });
      loadAll();
    }
    setMsg(`Updated slot #${slotId} role to ${role}.`);
  };

  const handleToggleStatus = async (fp, nextStatus) => {
    if (nextStatus === "REMOVED" && !window.confirm(`Remove normal fingerprint slot #${fp.finger_id}?`)) return;
    const res = await apiRequest(`/api/normal/fingerprints/${fp.id}`, {
      method: "PATCH",
      authArea: "normal",
      body: { status: nextStatus },
    });
    if (res.ok) {
      if (serialSnap.connected) {
        await webSerial.sendCommand(`SET_ROLE:${fp.finger_id}:${nextStatus === "ACTIVE" ? "NORMAL" : "NONE"}`);
      }
      loadAll();
    }
  };

  const usbNormalSlots = serialSnap.status.normal_slots || [];
  const cloudLive = slots.live_status;
  const cloudOnline = Boolean(cloudLive?.device_online && cloudLive?.sensor_status === "CONNECTED");

  return (
    <div className="container py-4">
      <div className="d-flex flex-wrap justify-content-between align-items-center mb-4 gap-2">
        <div>
          <h1 className="h4 text-white fw-bold mb-0">
            <i className="bi bi-person-check text-success me-2" />
            Normal Fingerprint Registration
          </h1>
          <small className="text-secondary">Authorized locker-unlock fingerprints</small>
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
            <code>DEFAULT_DEVICE_SECRET</code> matching <code>.env</code>) before clicking Enroll.
          </>
        )}
      </div>

      {msg && <div className="alert alert-success py-2">{msg}</div>}
      {err && <div className="alert alert-danger py-2">{err}</div>}

      <div className="dg-card p-4 mb-4">
        <div className="d-flex justify-content-between align-items-center mb-3">
          <h2 className="h6 text-info text-uppercase mb-0">Register Normal Fingerprint (2 Scans)</h2>
          <span className="badge text-bg-dark border border-info-subtle dg-mono">
            Capacity: {slots.capacity} | Occupied: {slots.occupied_slots?.length || 0}
          </span>
        </div>

        <form onSubmit={handleStartEnroll} className="row g-2 align-items-end">
          {serialSnap.connected || users.length === 0 ? (
            <div className="col-md-5">
              <label className="form-label small text-secondary">User Name</label>
              <input
                className="form-control dg-input"
                placeholder="Enter user name (e.g. Madhav)"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                required={!serialSnap.connected}
              />
            </div>
          ) : (
            <div className="col-md-5">
              <label className="form-label small text-secondary">Select User</label>
              <select className="form-select dg-select" value={selectedUserId} onChange={(e) => setSelectedUserId(e.target.value)} required>
                <option value="">Choose user...</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>{u.full_name} {u.user_code ? `(${u.user_code})` : ""}</option>
                ))}
              </select>
            </div>
          )}

          <div className="col-md-4">
            <label className="form-label small text-secondary">Available Unused Slot ID</label>
            <select className="form-select dg-select" value={selectedSlot} onChange={(e) => setSelectedSlot(e.target.value)} required>
              {slots.available_slots?.slice(0, 40).map((s) => (
                <option key={s} value={s}>Slot #{s} (Available)</option>
              ))}
            </select>
          </div>

          <div className="col-md-3">
            <button disabled={!serialSnap.connected && !selectedUserId && !fullName.trim()} className="btn btn-success w-100 fw-semibold">
              <i className="bi bi-fingerprint me-1" /> Enroll (2 Scans)
            </button>
          </div>
        </form>

        {true && (
          <form onSubmit={handleAddUser} className="row g-2 mt-3 pt-3 border-top border-secondary-subtle">
            <div className="col-md-4"><input className="form-control dg-input" placeholder="New User Name" value={fullName} onChange={(e) => setFullName(e.target.value)} required /></div>
            <div className="col-md-3"><input className="form-control dg-input" placeholder="User ID (optional)" value={userCode} onChange={(e) => setUserCode(e.target.value)} /></div>
            <div className="col-md-3"><input className="form-control dg-input" placeholder="Department" value={department} onChange={(e) => setDepartment(e.target.value)} /></div>
            <div className="col-md-2"><button className="btn btn-outline-success w-100">Add User</button></div>
          </form>
        )}

        {serialSnap.connected && serialSnap.error && (
          <div className="alert alert-danger py-2 mt-2 mb-0 small">{serialSnap.error}</div>
        )}
        {serialSnap.enrollProgress && serialSnap.enrollProgress.role === "NORMAL" && (
          <div className="mt-3 p-3 rounded bg-black bg-opacity-25 border border-info-subtle small">
            <div><strong>Slot #{serialSnap.enrollProgress.finger_id}</strong> — <span className="text-info">{serialSnap.deviceState}</span></div>
            <div className="text-light mt-1">{serialSnap.enrollProgress.message}</div>
          </div>
        )}

        {job && !serialSnap.connected && (
          <div className="mt-3 p-3 rounded bg-black bg-opacity-25 border border-info-subtle small">
            <div><strong>Job:</strong> <code>{job.job_id}</code> | <strong>Slot:</strong> #{job.finger_id} | <strong>Step:</strong> <span className="text-info">{job.progress_step || job.status}</span></div>
            <div className="text-light mt-1">{job.progress_message || "Scan twice on the AS608 sensor."}</div>
          </div>
        )}

        <div className="mt-3 small text-secondary">
          Existing Sensor Slots:{" "}
          {slots.occupied_slots?.length
            ? slots.occupied_slots.map((s) => (
                <span key={s} className="badge bg-secondary me-1">
                  #{s}
                  {serialSnap.connected && !usbNormalSlots.includes(s) && !(serialSnap.status.secret_slots || []).includes(s) && (
                    <button
                      type="button"
                      onClick={() => handleUsbAssignExisting(s, "NORMAL")}
                      className="btn btn-link btn-sm text-info p-0 ms-1 text-decoration-none"
                      title="Mark existing sensor slot as NORMAL"
                    >
                      +Normal
                    </button>
                  )}
                </span>
              ))
            : "None"}
        </div>
      </div>

      <div className="dg-card p-3">
        <h2 className="h6 text-white mb-3">Registered Normal Fingerprints</h2>
        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>User</th>
                <th>Fingerprint ID</th>
                <th>Type</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {fingerprints.length > 0 ? (
                fingerprints.map((fp) => (
                  <tr key={fp.id}>
                    <td>{fp.user_name} <small className="text-secondary">{formatTimestamp(fp.enrolled_at)}</small></td>
                    <td className="dg-mono text-info">#{fp.finger_id}</td>
                    <td><span className="badge dg-badge-normal">NORMAL</span></td>
                    <td><span className={`badge ${fp.status === "ACTIVE" ? "dg-badge-normal" : "dg-badge-unknown"}`}>{fp.status}</span></td>
                    <td className="d-flex gap-2">
                      <button onClick={() => handleToggleStatus(fp, fp.status === "ACTIVE" ? "DISABLED" : "ACTIVE")} className="btn btn-outline-warning btn-sm">
                        {fp.status === "ACTIVE" ? "Disable" : "Enable"}
                      </button>
                      <button onClick={() => handleToggleStatus(fp, "REMOVED")} className="btn btn-outline-danger btn-sm">
                        Remove
                      </button>
                    </td>
                  </tr>
                ))
              ) : serialSnap.connected && usbNormalSlots.length > 0 ? (
                usbNormalSlots.map((sid) => (
                  <tr key={sid}>
                    <td>{serialSnap.slotNames[String(sid)] || `User #${sid}`}</td>
                    <td className="dg-mono text-info">#{sid}</td>
                    <td><span className="badge dg-badge-normal">NORMAL</span></td>
                    <td><span className="badge dg-badge-normal">ACTIVE (USB)</span></td>
                    <td>
                      <button onClick={() => handleUsbAssignExisting(sid, "NONE")} className="btn btn-outline-danger btn-sm">
                        Unassign
                      </button>
                    </td>
                  </tr>
                ))
              ) : (
                <tr><td colSpan="5" className="text-center text-secondary py-4">No normal fingerprints registered yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
