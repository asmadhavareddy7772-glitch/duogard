import React, { useEffect, useMemo, useRef, useState } from "react";
import { webSerial } from "../services/webSerial";
import {
  isWebSerialSupported,
  loadSavedRecords,
  saveRecords,
} from "../services/simpleWebSerial";

function nowDateAndTime() {
  const d = new Date();
  return {
    date: d.toLocaleDateString(),
    time: d.toLocaleTimeString(),
  };
}

export default function MonitorPage() {
  const supported = isWebSerialSupported();
  const [usbConnected, setUsbConnected] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [usbError, setUsbError] = useState("");

  const [sensorStatus, setSensorStatus] = useState("DISCONNECTED"); // CONNECTED | DISCONNECTED
  const [sensorCapacity, setSensorCapacity] = useState(300);
  const [occupiedSlots, setOccupiedSlots] = useState([]);
  const [scanStatus, setScanStatus] = useState("Connect NodeMCU over USB to begin");

  const [selectedEnrollId, setSelectedEnrollId] = useState("AUTO");
  const [enrolling, setEnrolling] = useState(false);
  const [enrollMessage, setEnrollMessage] = useState("");
  const [enrollMessageType, setEnrollMessageType] = useState("info");

  const [records, setRecords] = useState(() => loadSavedRecords());

  const portRef = useRef(null);
  const readerRef = useRef(null);
  const writerRef = useRef(null);
  const readingRef = useRef(false);
  const lastResultAtRef = useRef(0);

  const freeSlots = useMemo(() => {
    const occ = new Set(occupiedSlots);
    const list = [];
    for (let id = 1; id <= sensorCapacity; id++) {
      if (!occ.has(id)) list.push(id);
    }
    return list;
  }, [occupiedSlots, sensorCapacity]);

  const successCount = useMemo(
    () => records.filter((r) => r.status === "Recognized").length,
    [records]
  );
  const unknownCount = useMemo(
    () => records.filter((r) => r.status === "Not recognized").length,
    [records]
  );

  const appendRecord = (fingerId, result, status) => {
    const { date, time } = nowDateAndTime();
    setRecords((prev) => {
      const next = [
        {
          id: `${Date.now()}-${Math.random().toString(16).slice(2, 6)}`,
          fingerId,
          result,
          status,
          date,
          time,
        },
        ...prev,
      ];
      saveRecords(next);
      return next;
    });
  };

  const cleanupPort = async (unexpectedMsg = "") => {
    readingRef.current = false;
    try {
      if (readerRef.current) await readerRef.current.cancel();
    } catch {
      // ignore
    }
    try {
      if (writerRef.current) {
        writerRef.current.releaseLock();
        writerRef.current = null;
      }
    } catch {
      // ignore
    }
    try {
      if (portRef.current) {
        await portRef.current.close();
        portRef.current = null;
      }
    } catch {
      // ignore
    }
    setUsbConnected(false);
    setSensorStatus("DISCONNECTED");
    setEnrolling(false);
    setScanStatus("NodeMCU USB disconnected");
    if (unexpectedMsg) setUsbError(unexpectedMsg);
  };

  useEffect(() => {
    if (!navigator?.serial) return;
    const onDisconnect = (ev) => {
      if (portRef.current && ev.target === portRef.current) {
        cleanupPort("USB cable disconnected or COM port lost.");
      }
    };
    navigator.serial.addEventListener("disconnect", onDisconnect);
    return () => {
      navigator.serial.removeEventListener("disconnect", onDisconnect);
      cleanupPort();
    };
  }, []);

  const sendSerialCommand = async (cmd) => {
    if (!writerRef.current) return false;
    try {
      await writerRef.current.write(new TextEncoder().encode(`${cmd}\n`));
      return true;
    } catch (err) {
      await cleanupPort(err?.message || "Failed writing to USB port.");
      return false;
    }
  };

  const handleJsonLine = (line) => {
    if (!line.startsWith("{")) return;
    let payload;
    try {
      payload = JSON.parse(line);
    } catch {
      return;
    }

    const ev = payload.event;
    if (ev === "SENSOR_INITIALIZING") {
      setScanStatus("SENSOR_INITIALIZING — Checking AS608 sensor...");
    } else if (ev === "SENSOR_CONNECTED") {
      setSensorStatus("CONNECTED");
      if (typeof payload.capacity === "number") setSensorCapacity(payload.capacity);
      if (Array.isArray(payload.occupied)) setOccupiedSlots(payload.occupied);
      if (Date.now() - lastResultAtRef.current > 3000) {
        setScanStatus("WAITING_FOR_FINGER — Place finger on sensor");
      }
    } else if (ev === "SENSOR_DISCONNECTED" || ev === "SENSOR_ERROR") {
      setSensorStatus("DISCONNECTED");
      setScanStatus(payload.message || "SENSOR_ERROR — AS608 disconnected (check D6 RX, D5 TX, 3.3V, GND)");
    } else if (ev === "WAITING_FOR_FINGER") {
      if (Date.now() - lastResultAtRef.current > 3000) {
        setScanStatus("WAITING_FOR_FINGER — Place finger on sensor");
      }
    } else if (ev === "FINGER_DETECTED") {
      setScanStatus("FINGER_DETECTED — Preparing capture...");
      appendRecord("—", "Finger detected", "Detected");
    } else if (ev === "CAPTURING") {
      setScanStatus("CAPTURING — Capturing fingerprint image...");
    } else if (ev === "CAPTURE_SUCCESS") {
      setScanStatus("CAPTURE_SUCCESS — Processing template...");
    } else if (ev === "VERIFYING") {
      setScanStatus("VERIFYING — Matching against AS608 database...");
    } else if (ev === "FINGER_MATCHED") {
      lastResultAtRef.current = Date.now();
      const fid = payload.finger_id;
      setScanStatus(`FINGER_MATCHED — Fingerprint ID #${fid}`);
      appendRecord(fid, "Finger matched", "Recognized");
    } else if (ev === "UNKNOWN_FINGER") {
      lastResultAtRef.current = Date.now();
      setScanStatus("UNKNOWN_FINGER — Invalid Fingerprint (not registered)");
      appendRecord("—", "Unknown fingerprint", "Not recognized");
    } else if (ev === "SCAN_UNCLEAR" || ev === "CAPTURE_FAILED") {
      setScanStatus(payload.message || "Scan unclear — place finger flat and try again");
    } else if (ev === "ENROLL_ACK") {
      setEnrolling(true);
      setEnrollMessageType("info");
      setEnrollMessage(`Slot #${payload.finger_id}: Enrollment started`);
    } else if (ev === "ENROLL_PROGRESS") {
      setEnrolling(true);
      setEnrollMessageType("info");
      setEnrollMessage(`Slot #${payload.finger_id} (${payload.step}): ${payload.message}`);
    } else if (ev === "ENROLL_SUCCESS") {
      lastResultAtRef.current = Date.now();
      setEnrolling(false);
      setEnrollMessageType("success");
      setEnrollMessage(`ENROLL_SUCCESS — Fingerprint enrolled and verified at Slot #${payload.finger_id}!`);
      appendRecord(payload.finger_id, "Fingerprint enrolled", "Enrolled");
    } else if (ev === "ENROLL_FAILED") {
      lastResultAtRef.current = Date.now();
      setEnrolling(false);
      setEnrollMessageType("danger");
      setEnrollMessage(payload.message || "ENROLL_FAILED — Enrollment failed.");
    } else if (ev === "TEST_EVENT") {
      setScanStatus(`TEST_EVENT — ${payload.message || "Diagnostic received"}`);
    }
  };

  const connectNodeMcu = async () => {
    if (!supported) {
      setUsbError("Web Serial is not supported here. Open http://localhost:5173 in Chrome or Microsoft Edge.");
      return;
    }
    setUsbError("");
    setConnecting(true);

    try {
      if (webSerial.connected) {
        await webSerial.disconnect();
      }
      const port = await navigator.serial.requestPort();
      if (!port.readable || !port.writable) {
        await port.open({ baudRate: 115200 });
      }
      try {
        await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      } catch {
        // ignore if unsupported by adapter
      }

      portRef.current = port;
      writerRef.current = port.writable.getWriter();
      setUsbConnected(true);
      setConnecting(false);
      setScanStatus("Connected over USB — checking AS608 sensor...");

      readingRef.current = true;
      const decoder = new TextDecoder();
      let buffer = "";
      readerRef.current = port.readable.getReader();

      (async () => {
        try {
          while (readingRef.current) {
            const { value, done } = await readerRef.current.read();
            if (done) break;
            if (value) {
              buffer += decoder.decode(value, { stream: true });
              const lines = buffer.split(/\r?\n/);
              buffer = lines.pop() || "";
              for (const raw of lines) {
                const trimmed = raw.trim();
                if (trimmed) handleJsonLine(trimmed);
              }
            }
          }
        } catch (err) {
          if (readingRef.current) {
            await cleanupPort(err?.message || "USB serial read interrupted.");
          }
        } finally {
          try {
            readerRef.current?.releaseLock();
          } catch {
            // ignore
          }
          readerRef.current = null;
        }
      })();

      setTimeout(() => {
        if (readingRef.current) sendSerialCommand("STATUS");
      }, 350);
    } catch (err) {
      setConnecting(false);
      setUsbError(err?.message || "Could not connect to NodeMCU COM port.");
    }
  };

  const startEnrollment = async () => {
    if (!usbConnected || sensorStatus !== "CONNECTED") return;
    setEnrollMessage("");
    setEnrolling(true);
    const slotNum = selectedEnrollId === "AUTO" ? 0 : parseInt(selectedEnrollId, 10) || 0;
    await sendSerialCommand(`ENROLL:${slotNum}`);
  };

  const clearRecords = () => {
    setRecords([]);
    saveRecords([]);
  };

  return (
    <div className="container py-4">
      <div className="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-4">
        <div className="d-flex align-items-center gap-3">
          <span className="dg-brand-icon">
            <i className="bi bi-fingerprint" />
          </span>
          <div>
            <h1 className="h4 fw-bold text-white mb-0">DUOGUARD – FINGERPRINT MONITOR</h1>
            <small className="text-info dg-mono">USB SERIAL OFFLINE MODE (115200 BAUD)</small>
          </div>
        </div>

        <div className="d-flex gap-2">
          <button
            type="button"
            onClick={connectNodeMcu}
            disabled={usbConnected || connecting || !supported}
            className="btn btn-primary fw-semibold"
          >
            <i className="bi bi-usb-plug me-2" />
            {connecting ? "Connecting..." : "CONNECT NODEMCU"}
          </button>
          <button
            type="button"
            onClick={() => cleanupPort("")}
            disabled={!usbConnected}
            className="btn btn-outline-danger fw-semibold"
          >
            Disconnect
          </button>
        </div>
      </div>

      {!supported && (
        <div className="alert alert-danger py-2">
          Web Serial API is unavailable in this browser. Open <code>http://localhost:5173</code> in Chrome or Microsoft Edge.
        </div>
      )}
      {usbError && <div className="alert alert-warning py-2">{usbError}</div>}

      <div className="row g-3 mb-4">
        <div className="col-md-4">
          <div className="dg-stat-card h-100">
            <div className="small text-secondary text-uppercase">Sensor Connection Status</div>
            <div className={`fs-5 fw-bold mt-1 ${usbConnected && sensorStatus === "CONNECTED" ? "text-success" : "text-danger"}`}>
              {!usbConnected ? "USB Disconnected" : sensorStatus === "CONNECTED" ? "AS608 Connected & Ready" : "Sensor Disconnected"}
            </div>
            <div className="small text-secondary mt-1 dg-mono">
              {usbConnected && sensorStatus === "CONNECTED"
                ? `Capacity: ${sensorCapacity} | Enrolled Slots: ${occupiedSlots.length}`
                : "Wire check: D6(RX) / D5(TX) / 3.3V / GND"}
            </div>
          </div>
        </div>

        <div className="col-md-4">
          <div className="dg-stat-card h-100">
            <div className="small text-secondary text-uppercase">Fingerprint Scanning Status</div>
            <div className="fs-6 fw-semibold text-info mt-1">{scanStatus}</div>
            <div className="small text-secondary mt-1">
              {usbConnected && sensorStatus === "CONNECTED" ? "Place a finger on the AS608 optical window" : "Waiting for NodeMCU connection"}
            </div>
          </div>
        </div>

        <div className="col-md-2 col-6">
          <div className="dg-stat-card h-100">
            <div className="small text-secondary text-uppercase">Successful Scans</div>
            <div className="fs-2 fw-bold text-success mt-1">{successCount}</div>
          </div>
        </div>

        <div className="col-md-2 col-6">
          <div className="dg-stat-card h-100">
            <div className="small text-secondary text-uppercase">Unknown Scans</div>
            <div className="fs-2 fw-bold text-warning mt-1">{unknownCount}</div>
          </div>
        </div>
      </div>

      <div className="dg-card p-4 mb-4">
        <div className="d-flex flex-wrap justify-content-between align-items-center mb-3 gap-2">
          <h2 className="h6 text-info text-uppercase mb-0">Fingerprint Enrollment (Two Scans Required)</h2>
          <span className="small text-secondary dg-mono">
            Occupied IDs: {occupiedSlots.length ? occupiedSlots.map((id) => `#${id}`).join(", ") : "None"}
          </span>
        </div>

        <div className="row g-2 align-items-end">
          <div className="col-md-7">
            <label className="form-label small text-secondary">Target Unused Fingerprint ID</label>
            <select
              className="form-select dg-select"
              value={selectedEnrollId}
              onChange={(e) => setSelectedEnrollId(e.target.value)}
              disabled={!usbConnected || sensorStatus !== "CONNECTED" || enrolling}
            >
              <option value="AUTO">Automatic Next Free ID ({freeSlots[0] ? `#${freeSlots[0]}` : "None"})</option>
              {freeSlots.slice(0, 40).map((id) => (
                <option key={id} value={String(id)}>Slot #{id} (Free)</option>
              ))}
            </select>
          </div>
          <div className="col-md-5">
            <button
              type="button"
              onClick={startEnrollment}
              disabled={!usbConnected || sensorStatus !== "CONNECTED" || enrolling}
              className="btn btn-success w-100 fw-semibold"
            >
              <i className="bi bi-fingerprint me-2" />
              {enrolling ? "Enrollment In Progress..." : "START ENROLLMENT"}
            </button>
          </div>
        </div>

        <div className="small text-secondary mt-2">
          When started, place the same finger on the AS608 sensor for Scan 1/2, lift when prompted, and place it again for Scan 2/2.
        </div>

        {enrollMessage && (
          <div className={`alert alert-${enrollMessageType} py-2 mt-3 mb-0 small`}>
            {enrollMessage}
          </div>
        )}
      </div>

      <div className="dg-card p-3">
        <div className="d-flex justify-content-between align-items-center mb-3">
          <h2 className="h6 text-white mb-0">Live Fingerprint Records</h2>
          <button
            type="button"
            onClick={clearRecords}
            disabled={records.length === 0}
            className="btn btn-outline-secondary btn-sm"
          >
            Clear Records
          </button>
        </div>

        <div className="table-responsive">
          <table className="table table-dark table-hover align-middle mb-0">
            <thead>
              <tr>
                <th>No.</th>
                <th>Fingerprint ID</th>
                <th>Scan Result</th>
                <th>Status</th>
                <th>Date</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {records.length === 0 ? (
                <tr>
                  <td colSpan="6" className="text-center text-secondary py-4">
                    No fingerprint events recorded yet. Connect NodeMCU and place your finger on the AS608 sensor.
                  </td>
                </tr>
              ) : (
                records.map((r, idx) => (
                  <tr key={r.id}>
                    <td className="dg-mono text-secondary">{records.length - idx}</td>
                    <td className="dg-mono text-info">{r.fingerId === "—" ? "—" : `#${r.fingerId}`}</td>
                    <td>{r.result}</td>
                    <td>
                      <span
                        className={`badge ${
                          r.status === "Recognized" || r.status === "Enrolled"
                            ? "dg-badge-normal"
                            : r.status === "Not recognized"
                            ? "dg-badge-duress"
                            : "text-bg-info"
                        }`}
                      >
                        {r.status}
                      </span>
                    </td>
                    <td className="small text-secondary">{r.date}</td>
                    <td className="small text-secondary dg-mono">{r.time}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
