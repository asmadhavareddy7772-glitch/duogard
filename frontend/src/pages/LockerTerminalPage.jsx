import React, { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import LockerAnimation from "../components/LockerAnimation";
import { apiRequest } from "../services/api";
import { webSerial } from "../services/webSerial";

function describeHardwareStatus(serialSnap, live, networkErr) {
  // Prefer direct USB Web Serial status whenever NodeMCU is connected over USB
  if (serialSnap.connected) {
    if (!serialSnap.status.sensor_connected) {
      return {
        mode: "USB",
        badgeClass: serialSnap.deviceState === "SENSOR_INITIALIZING" || serialSnap.deviceState === "CONNECTED" ? "bg-info text-dark" : "bg-danger",
        label: serialSnap.deviceState || "SENSOR_ERROR",
        detail: serialSnap.deviceMessage || "NodeMCU connected over USB, checking AS608 sensor (D6 RX, D5 TX, 3.3V, GND).",
        canScan: false,
      };
    }
    return {
      mode: "USB",
      badgeClass: "bg-success",
      label: serialSnap.deviceState || "WAITING_FOR_FINGER",
      detail: `USB Serial 115200 active • ${serialSnap.status.occupied?.length || 0}/${serialSnap.status.capacity || 300} sensor templates`,
      canScan: true,
    };
  }

  if (networkErr || !live || live.backend_status !== "ONLINE") {
    return {
      mode: "NONE",
      badgeClass: "bg-warning text-dark",
      label: "NodeMCU Disconnected",
      detail: serialSnap.supported
        ? "Click 'Connect NodeMCU (USB)' above to scan directly over USB without Wi-Fi or server."
        : "Browser lacks Web Serial API. Open this page in Chrome/Edge or use Arduino Serial Monitor at 115200 baud.",
      canScan: false,
    };
  }
  if (!live.device_online || live.esp8266_status !== "ONLINE") {
    return {
      mode: "HTTP",
      badgeClass: "bg-warning text-dark",
      label: "ESP8266 Offline",
      detail: "Click 'Connect NodeMCU (USB)' to run offline via USB, or connect ESP8266 Wi-Fi.",
      canScan: false,
    };
  }
  if (live.sensor_status === "COMM_ERROR") {
    return {
      mode: "HTTP",
      badgeClass: "bg-danger",
      label: "Sensor Communication Error",
      detail: live.sensor_detail || "AS608 UART communication failure.",
      canScan: false,
    };
  }
  if (live.sensor_status !== "CONNECTED") {
    return {
      mode: "HTTP",
      badgeClass: "bg-danger",
      label: "Sensor Disconnected",
      detail: live.sensor_detail || "AS608 sensor not detected.",
      canScan: false,
    };
  }
  return {
    mode: "HTTP",
    badgeClass: "bg-success",
    label: "Sensor Connected & Ready",
    detail: live.sensor_detail || "AS608 sensor ready",
    canScan: true,
  };
}

export default function LockerTerminalPage({ portalTitle = "BIOMETRIC LOCKER SCAN" }) {
  const [serialSnap, setSerialSnap] = useState(() => webSerial.getSnapshot());
  const [lockerState, setLockerState] = useState("LOCKED"); // LOCKED | SCANNING | OPEN | DENIED
  const [headline, setHeadline] = useState("DUOGUARD");
  const [statusMsg, setStatusMsg] = useState("Connect NodeMCU via USB, then place your finger on the sensor.");
  const [detectionLabel, setDetectionLabel] = useState("Ready");
  const [verificationBadge, setVerificationBadge] = useState("");
  const [userName, setUserName] = useState("Authorized User");
  const [challengeId, setChallengeId] = useState("");
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [liveStatus, setLiveStatus] = useState(null);
  const [backendOffline, setBackendOffline] = useState(false);
  const [gpsEnabled, setGpsEnabled] = useState(false);
  const [gpsLabel, setGpsLabel] = useState("Browser GPS: Off (Site / Fallback)");

  const pollRef = useRef(null);
  const countRef = useRef(null);
  const lastSeenEventIdRef = useRef(null);
  const lastSerialTsRef = useRef(0);
  const coordsRef = useRef({ latitude: null, longitude: null });

  const requestBrowserLocation = (enable) => {
    if (!enable) {
      setGpsEnabled(false);
      coordsRef.current = { latitude: null, longitude: null };
      setGpsLabel("Browser GPS: Off (Site / Fallback)");
      return;
    }
    if (!navigator?.geolocation) {
      setGpsEnabled(false);
      setGpsLabel("Browser GPS: Unsupported in browser");
      return;
    }
    setGpsEnabled(true);
    setGpsLabel("Requesting GPS permission...");
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        coordsRef.current = {
          latitude: Number(pos.coords.latitude.toFixed(6)),
          longitude: Number(pos.coords.longitude.toFixed(6)),
        };
        setGpsLabel(`Browser GPS: ${coordsRef.current.latitude}, ${coordsRef.current.longitude}`);
      },
      () => {
        setGpsEnabled(false);
        coordsRef.current = { latitude: null, longitude: null };
        setGpsLabel("Browser GPS: Denied / Unavailable");
      },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 }
    );
  };

  const stopTimers = () => {
    if (pollRef.current) clearInterval(pollRef.current);
    if (countRef.current) clearInterval(countRef.current);
    pollRef.current = null;
    countRef.current = null;
  };

  useEffect(() => {
    const unsub = webSerial.subscribe((snap) => {
      console.debug("[DuoGuard React] Event received by React (Locker):", snap.deviceState);
      setSerialSnap(snap);
      if (snap.connected) {
        if (snap.deviceState === "SENSOR_INITIALIZING" || snap.deviceState === "CONNECTED") {
          setDetectionLabel(snap.deviceState);
          setStatusMsg(snap.deviceMessage || "Initializing AS608 fingerprint sensor...");
        } else if (snap.deviceState === "SENSOR_ERROR") {
          setLockerState("LOCKED");
          setHeadline("SENSOR_ERROR");
          setDetectionLabel("SENSOR_ERROR");
          setStatusMsg(snap.deviceMessage || "AS608 communication error.");
        } else if (snap.deviceState === "FINGER_DETECTED") {
          setLockerState("SCANNING");
          setHeadline("FINGER_DETECTED");
          setDetectionLabel("FINGER_DETECTED");
          setStatusMsg("Finger detected on AS608 — preparing capture...");
        } else if (snap.deviceState === "CAPTURING") {
          setLockerState("SCANNING");
          setHeadline("CAPTURING");
          setDetectionLabel("CAPTURING");
          setStatusMsg(snap.deviceMessage || "Capturing fingerprint image...");
        } else if (snap.deviceState === "VERIFYING") {
          setLockerState("SCANNING");
          setHeadline("VERIFYING");
          setDetectionLabel("VERIFYING");
          setStatusMsg("Verifying fingerprint against AS608 templates...");
        } else if (snap.deviceState === "WAITING_FOR_FINGER") {
          const recentlyFinished = snap.lastScanResult && Date.now() - snap.lastScanResult.ts < 3000;
          if (!recentlyFinished) {
            setDetectionLabel("WAITING_FOR_FINGER");
            setStatusMsg("AS608 ready — place your finger on the sensor.");
          }
        }
      }
      if (snap.lastScanResult && snap.lastScanResult.ts !== lastSerialTsRef.current) {
        lastSerialTsRef.current = snap.lastScanResult.ts;
        const r = snap.lastScanResult;

        // Classify via Render Flask backend (DB role check, history logging, silent duress SMS/Email + GPS)
        (async () => {
          const payload = {
            device_id: "duoguard-locker-01",
            challenge_id: "AUTO",
            finger_id: typeof r.finger_id === "number" ? r.finger_id : -1,
            confidence: r.confidence || 0,
            event_uuid: r.event_uuid || `usb-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`,
          };
          if (coordsRef.current.latitude !== null && coordsRef.current.longitude !== null) {
            payload.latitude = coordsRef.current.latitude;
            payload.longitude = coordsRef.current.longitude;
          }

          const res = await apiRequest("/api/challenges/usb-scan", {
            method: "POST",
            body: payload,
            timeoutMs: 12000,
          });

          if (res.ok && res.data) {
            const d = res.data;
            if (d.lock_authorized) {
              setUserName(d.user_name || "Authorized User");
              setHeadline(d.headline || "ACCESS GRANTED");
              setDetectionLabel("FINGER_MATCHED");
              setVerificationBadge(`Slot #${r.finger_id} Verified`);
              setStatusMsg(d.message || "Fingerprint Recognized");
              setLockerState("OPEN");
              if (r.finger_id > 0 && r.result !== "NORMAL") {
                webSerial.sendCommand(`SET_ROLE:${r.finger_id}:NORMAL`);
              }
            } else if (d.verification_status === "NOT_REGISTERED") {
              setHeadline("INVALID FINGERPRINT");
              setDetectionLabel("UNKNOWN_FINGER");
              setVerificationBadge("ACCESS DENIED");
              setStatusMsg("Invalid Fingerprint");
              setLockerState("DENIED");
            } else {
              // Silent duress or disabled fingerprint: neutral UI, keep locked, NO secret hint
              setHeadline("DUOGUARD");
              setDetectionLabel("Verification incomplete");
              setVerificationBadge("Locker Secured");
              setStatusMsg(d.message || "Verification incomplete. Please try again.");
              setLockerState("DENIED");
            }
            return;
          }

          // Honest fallback if backend is unreachable
          if (r.unlocked) {
            setUserName(r.user_name || "Authorized User");
            setHeadline(r.headline || "ACCESS GRANTED");
            setDetectionLabel("FINGER_MATCHED");
            setVerificationBadge(`Slot #${r.finger_id} Verified (Local USB)`);
            setStatusMsg(r.message || "Fingerprint Recognized");
            setLockerState("OPEN");
          } else if (r.result === "INVALID") {
            setHeadline("INVALID FINGERPRINT");
            setDetectionLabel("UNKNOWN_FINGER");
            setVerificationBadge("ACCESS DENIED");
            setStatusMsg("Invalid Fingerprint");
            setLockerState("DENIED");
          } else if (r.result === "UNASSIGNED") {
            setHeadline("FINGER_MATCHED");
            setDetectionLabel(`FINGER_MATCHED (Slot #${r.finger_id})`);
            setVerificationBadge(`Slot #${r.finger_id} Unassigned`);
            setStatusMsg(r.message || `Matched Slot #${r.finger_id}.`);
            setLockerState("LOCKED");
          } else {
            setHeadline("DUOGUARD");
            setDetectionLabel("Verification incomplete");
            setVerificationBadge("Locker Secured");
            setStatusMsg(r.message || "Verification incomplete. Please try again.");
            setLockerState("DENIED");
          }
        })();
      }
    });
    return unsub;
  }, []);

  const applyScanOutcome = (ev) => {
    if (!ev) return;
    stopTimers();
    setChallengeId("");
    if (ev.lock_authorized) {
      setUserName(ev.user_name || "Authorized User");
      setHeadline(ev.headline || "ACCESS GRANTED");
      setDetectionLabel("Finger successfully identified");
      setVerificationBadge("Registered Fingerprint Verified");
      setStatusMsg(ev.message || "Fingerprint recognized. Welcome, Authorized User.");
      setLockerState("OPEN");
    } else if (ev.verification_status === "NOT_REGISTERED") {
      setHeadline("INVALID FINGERPRINT");
      setDetectionLabel("Finger not registered");
      setVerificationBadge("Unregistered Fingerprint");
      setStatusMsg("Invalid Fingerprint");
      setLockerState("DENIED");
    } else {
      setHeadline("DUOGUARD");
      setDetectionLabel("Verification incomplete");
      setVerificationBadge("Not Authorized");
      setStatusMsg(ev.message || "Verification incomplete. Please try again.");
      setLockerState("DENIED");
    }
  };

  const fetchLiveStatus = async () => {
    const res = await apiRequest("/api/system/live-status");
    if (!res.ok) {
      setBackendOffline(true);
      setLiveStatus(null);
      return null;
    }
    setBackendOffline(false);
    setLiveStatus(res.data);

    const latest = res.data.latest_public_event;
    if (latest && latest.id) {
      if (lastSeenEventIdRef.current === null) {
        lastSeenEventIdRef.current = latest.id;
      } else if (latest.id !== lastSeenEventIdRef.current) {
        lastSeenEventIdRef.current = latest.id;
        applyScanOutcome(latest);
      }
    } else if (lastSeenEventIdRef.current === null) {
      lastSeenEventIdRef.current = 0;
    }
    if (res.data.scan_stage === "FINGER_DETECTED" && !pollRef.current) {
      setLockerState("SCANNING");
      setHeadline("FINGER DETECTED");
      setDetectionLabel("Finger detected — verifying template...");
      setStatusMsg("Hold finger steady for backend verification...");
    }
    return res.data;
  };

  useEffect(() => {
    fetchLiveStatus();
    requestBrowserLocation(true);
    const healthTimer = setInterval(fetchLiveStatus, 1200);
    return () => {
      clearInterval(healthTimer);
      stopTimers();
    };
  }, []);

  const hw = describeHardwareStatus(serialSnap, liveStatus, backendOffline);

  const startScan = async () => {
    if (serialSnap.connected) {
      if (!serialSnap.status.sensor_connected) {
        setLockerState("LOCKED");
        setHeadline("SENSOR DISCONNECTED");
        setDetectionLabel("Sensor disconnected");
        setStatusMsg("AS608 did not respond. Check 3.3V, GND, D6 RX, D5 TX.");
        return;
      }
      setLockerState("SCANNING");
      setHeadline("PLACE YOUR FINGER");
      setDetectionLabel("Waiting for a finger...");
      setVerificationBadge("USB Offline Active");
      setStatusMsg("Place your finger on the AS608 sensor now.");
      await webSerial.sendCommand("STATUS");
      return;
    }

    stopTimers();
    const freshLive = await fetchLiveStatus();
    const freshHw = describeHardwareStatus(serialSnap, freshLive, !freshLive);
    if (!freshHw.canScan) {
      setLockerState("LOCKED");
      setHeadline("SENSOR UNAVAILABLE");
      setDetectionLabel(freshHw.label);
      setStatusMsg(freshHw.detail);
      setVerificationBadge("");
      return;
    }

    setLockerState("SCANNING");
    setHeadline("PLACE YOUR FINGER");
    setDetectionLabel("Waiting for a finger...");
    setVerificationBadge("Verifying with sensor");
    setStatusMsg("Place your registered finger firmly on the AS608 sensor.");

    const challengeBody = { device_id: "duoguard-locker-01" };
    if (coordsRef.current.latitude !== null && coordsRef.current.longitude !== null) {
      challengeBody.latitude = coordsRef.current.latitude;
      challengeBody.longitude = coordsRef.current.longitude;
    }

    const { ok, data } = await apiRequest("/api/challenges", {
      method: "POST",
      body: challengeBody,
    });

    if (!ok) {
      setLockerState("LOCKED");
      setDetectionLabel("Server error");
      setVerificationBadge("");
      setStatusMsg(data.error || "Unable to reach DuoGuard backend. Locker remains locked.");
      return;
    }

    const chId = data.challenge_id;
    setChallengeId(chId);
    setSecondsLeft(data.expires_in_seconds || 60);

    countRef.current = setInterval(() => {
      setSecondsLeft((prev) => Math.max(0, prev - 1));
    }, 1000);

    pollRef.current = setInterval(async () => {
      const res = await apiRequest(`/api/challenges/${encodeURIComponent(chId)}`);
      if (!res.ok) {
        stopTimers();
        setLockerState("LOCKED");
        setDetectionLabel("Backend connection interrupted");
        setVerificationBadge("");
        setStatusMsg(res.data?.error || "Backend unavailable. Locker remains locked.");
        return;
      }

      const d = res.data;
      if (d.live_status) setLiveStatus(d.live_status);

      const curHw = describeHardwareStatus(serialSnap, d.live_status, false);
      if (d.status === "PENDING") {
        if (!curHw.canScan) {
          stopTimers();
          setChallengeId("");
          setLockerState("LOCKED");
          setHeadline(curHw.label.toUpperCase());
          setDetectionLabel(curHw.label);
          setVerificationBadge("Hardware Error");
          setStatusMsg(curHw.detail);
          return;
        }
        if (d.scan_stage === "FINGER_DETECTED") {
          setDetectionLabel("Finger detected — matching template...");
          setStatusMsg("Finger detected! Hold steady for verification...");
        } else if (d.scan_stage === "WAITING_FOR_FINGER") {
          setDetectionLabel("Waiting for a finger...");
        }
        return;
      }

      if (d.status === "AUTHENTICATED" && d.lock_authorized) {
        stopTimers();
        setChallengeId("");
        setUserName(d.user_name || "Authorized User");
        setHeadline(d.headline || "ACCESS GRANTED");
        setDetectionLabel("Finger successfully identified");
        setVerificationBadge("Registered Fingerprint Verified");
        setStatusMsg(d.message || "Fingerprint recognized. Welcome, Authorized User.");
        setLockerState("OPEN");
      } else if (d.verification_status === "NOT_REGISTERED") {
        stopTimers();
        setChallengeId("");
        setHeadline("INVALID FINGERPRINT");
        setDetectionLabel("Finger not registered");
        setVerificationBadge("Unregistered Fingerprint");
        setStatusMsg("Invalid Fingerprint");
        setLockerState("DENIED");
      } else if (d.status === "DENIED" || d.status === "EXPIRED") {
        stopTimers();
        setChallengeId("");
        setHeadline("DUOGUARD");
        setDetectionLabel(d.status === "EXPIRED" ? "Scan timed out" : "Verification incomplete");
        setVerificationBadge(d.status === "EXPIRED" ? "Timed Out" : "Not Authorized");
        setStatusMsg(d.message || "Verification incomplete. Please try again.");
        setLockerState("DENIED");
      }
    }, 900);
  };

  return (
    <div className="container py-4">
      <div className="d-flex justify-content-between align-items-center mb-4">
        <Link to="/" className="text-decoration-none text-white d-flex align-items-center gap-2">
          <span className="dg-brand-icon">
            <i className="bi bi-fingerprint" />
          </span>
          <div>
            <div className="fw-bold">DuoGuard</div>
            <small className="text-info dg-mono">{portalTitle}</small>
          </div>
        </Link>
        <div className="d-flex gap-2">
          <Link to="/" className="btn btn-outline-secondary btn-sm">Home</Link>
          <Link to="/admin/dashboard" className="btn btn-outline-info btn-sm">Dashboard</Link>
        </div>
      </div>

      <div className="row justify-content-center">
        <div className="col-lg-7">
          <div className="dg-card p-4 p-md-5 text-center">
            <div className="d-flex flex-wrap justify-content-center gap-2 mb-3">
              <span className={`badge ${hw.badgeClass} px-3 py-2`}>
                <i className="bi bi-cpu me-1" /> {hw.label}
              </span>
              {!serialSnap.connected ? (
                <button
                  type="button"
                  onClick={() => webSerial.connect()}
                  disabled={serialSnap.connecting || !serialSnap.supported}
                  className="btn btn-outline-info btn-sm fw-semibold"
                >
                  <i className="bi bi-usb-plug me-1" />
                  {serialSnap.connecting ? "Connecting USB..." : "Connect NodeMCU (USB)"}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => webSerial.disconnect()}
                  className="btn btn-outline-secondary btn-sm"
                >
                  <i className="bi bi-usb-symbol me-1" /> Disconnect USB
                </button>
              )}
              {liveStatus?.wifi_ssid && liveStatus.device_online && !serialSnap.connected && (
                <span className="badge text-bg-dark border border-info-subtle text-info px-3 py-2 dg-mono">
                  <i className="bi bi-wifi me-1" /> {liveStatus.wifi_ssid} ({liveStatus.ip_address})
                </span>
              )}
            </div>

            {serialSnap.error && (
              <div className="alert alert-warning py-2 small text-start mb-3">
                <strong>USB Connection:</strong> {serialSnap.error}
              </div>
            )}

            <LockerAnimation state={lockerState} userName={userName} />

            <div className={`mt-3 h5 fw-bold dg-mono ${lockerState === "OPEN" ? "text-success" : lockerState === "DENIED" ? "text-warning" : "text-info"}`}>
              {headline}
            </div>
            <p className="mb-2 text-light">{statusMsg}</p>

            <div className="small text-secondary mb-2 dg-mono">
              Status: <span className="text-info">{detectionLabel}</span>
              {verificationBadge ? <> | Verification: <span className="text-light">{verificationBadge}</span></> : null}
            </div>

            <div className="d-flex justify-content-center align-items-center gap-2 mb-3">
              <div className="form-check form-switch m-0">
                <input
                  className="form-check-input"
                  type="checkbox"
                  id="gpsSwitch"
                  checked={gpsEnabled}
                  onChange={(e) => requestBrowserLocation(e.target.checked)}
                />
                <label className="form-check-label small text-secondary dg-mono" htmlFor="gpsSwitch">
                  <i className="bi bi-geo-alt me-1 text-info" />
                  {gpsLabel}
                </label>
              </div>
            </div>

            {!hw.canScan && (
              <div className="alert alert-secondary py-2 small text-start mb-3">
                <strong>Status:</strong> {hw.detail}
              </div>
            )}

            {challengeId && lockerState === "SCANNING" && (
              <div className="mb-3 p-2 rounded bg-black bg-opacity-25 border border-info-subtle small dg-mono d-flex justify-content-between px-3">
                <span className="text-secondary">Session: <span className="text-info">{challengeId.slice(0, 10)}...</span></span>
                <span className="text-warning">{secondsLeft}s remaining</span>
              </div>
            )}

            <div className="d-grid gap-2">
              <button
                onClick={startScan}
                disabled={lockerState === "SCANNING" || !hw.canScan}
                className="btn btn-primary btn-lg fw-semibold"
              >
                <i className="bi bi-fingerprint me-2" />
                {!hw.canScan
                  ? "Connect NodeMCU to Scan"
                  : serialSnap.connected
                  ? (lockerState === "SCANNING" ? detectionLabel : "Ready — Place Finger on Sensor")
                  : lockerState === "SCANNING"
                  ? detectionLabel
                  : "Start Fingerprint Scan"}
              </button>
              {lockerState === "OPEN" && (
                <button
                  onClick={() => {
                    setLockerState("LOCKED");
                    setHeadline("DUOGUARD");
                    setDetectionLabel("Ready");
                    setVerificationBadge("");
                    setStatusMsg("Locker secured. Place your finger on the sensor when ready.");
                  }}
                  className="btn btn-outline-secondary btn-sm"
                >
                  Close & Re-Lock Display
                </button>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
