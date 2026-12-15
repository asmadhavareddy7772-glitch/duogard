// Browser Web Serial singleton for DuoGuard Offline USB Mode (no Wi-Fi, no Flask required).

const STORAGE_NAMES_KEY = "dg_offline_names";
const STORAGE_EVENTS_KEY = "dg_offline_events";
const STORAGE_INCIDENTS_KEY = "dg_offline_incidents";

function loadJson(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function saveJson(key, val) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch {
    // ignore storage quota errors
  }
}

class DuoGuardWebSerial {
  constructor() {
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.connected = false;
    this.connecting = false;
    this.error = "";
    this.status = {
      sensor_connected: false,
      capacity: 300,
      occupied: [],
      normal_slots: [],
      secret_slots: [],
      counts: { normal: 0, secret: 0, invalid: 0 },
    };
    this.scanStage = "IDLE";
    this.lastScanResult = null;
    this.enrollProgress = null;
    this.enrollResult = null;
    this.serialLines = [];
    this.slotNames = loadJson(STORAGE_NAMES_KEY, {});
    this.events = loadJson(STORAGE_EVENTS_KEY, []);
    this.incidents = loadJson(STORAGE_INCIDENTS_KEY, []);
    this.listeners = new Set();
    this._readLoopActive = false;

    if (typeof navigator !== "undefined" && navigator.serial) {
      navigator.serial.addEventListener("disconnect", (ev) => {
        if (this.port && ev.target === this.port) {
          this.handleUnexpectedDisconnect("USB cable unplugged or COM port disconnected.");
        }
      });
    }
  }

  isSupported() {
    return typeof navigator !== "undefined" && "serial" in navigator;
  }

  subscribe(fn) {
    this.listeners.add(fn);
    fn(this.getSnapshot());
    return () => this.listeners.delete(fn);
  }

  notify() {
    const snap = this.getSnapshot();
    this.listeners.forEach((fn) => fn(snap));
  }

  setSlotName(fingerId, name) {
    this.slotNames = { ...this.slotNames, [String(fingerId)]: name };
    saveJson(STORAGE_NAMES_KEY, this.slotNames);
    this.notify();
  }

  appendEvent(ev) {
    this.events = [ev, ...this.events].slice(0, 100);
    saveJson(STORAGE_EVENTS_KEY, this.events);
  }

  appendIncident(inc) {
    this.incidents = [inc, ...this.incidents].slice(0, 100);
    saveJson(STORAGE_INCIDENTS_KEY, this.incidents);
  }

  getSnapshot() {
    return {
      supported: this.isSupported(),
      connected: this.connected,
      connecting: this.connecting,
      error: this.error,
      status: this.status,
      scanStage: this.scanStage,
      lastScanResult: this.lastScanResult,
      enrollProgress: this.enrollProgress,
      enrollResult: this.enrollResult,
      serialLines: this.serialLines,
      slotNames: this.slotNames,
      events: this.events,
      incidents: this.incidents,
    };
  }

  async connect() {
    if (!this.isSupported()) {
      this.error = "Web Serial is not supported in this browser. Open http://localhost:5173 in Chrome or Edge.";
      this.notify();
      return false;
    }
    this.error = "";
    this.connecting = true;
    this.notify();

    try {
      const port = await navigator.serial.requestPort();
      await port.open({ baudRate: 115200 });
      try {
        await port.setSignals({ dataTerminalReady: false, requestToSend: false });
      } catch {
        // Not all adapters support setSignals
      }

      this.port = port;
      this.writer = port.writable.getWriter();
      this.connected = true;
      this.connecting = false;
      this.notify();

      this._startReadLoop();
      setTimeout(() => {
        if (this.connected) this.sendCommand("STATUS");
      }, 300);
      return true;
    } catch (err) {
      this.connecting = false;
      this.connected = false;
      this.error = err?.message || "Could not open NodeMCU COM port.";
      this.notify();
      return false;
    }
  }

  async disconnect() {
    this._readLoopActive = false;
    try {
      if (this.reader) await this.reader.cancel();
    } catch {
      // ignore
    }
    try {
      if (this.writer) {
        this.writer.releaseLock();
        this.writer = null;
      }
    } catch {
      // ignore
    }
    try {
      if (this.port) {
        await this.port.close();
        this.port = null;
      }
    } catch {
      // ignore
    }
    this.connected = false;
    this.status = { ...this.status, sensor_connected: false };
    this.notify();
  }

  handleUnexpectedDisconnect(msg) {
    this._readLoopActive = false;
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.connected = false;
    this.error = msg;
    this.status = { ...this.status, sensor_connected: false };
    this.notify();
  }

  async sendCommand(cmd) {
    if (!this.connected || !this.writer) return false;
    try {
      const encoded = new TextEncoder().encode(`${cmd.trim()}\n`);
      await this.writer.write(encoded);
      return true;
    } catch (err) {
      this.handleUnexpectedDisconnect(err?.message || "USB write error.");
      return false;
    }
  }

  async _startReadLoop() {
    if (!this.port?.readable) return;
    this._readLoopActive = true;
    const decoder = new TextDecoder();
    let buffer = "";
    this.reader = this.port.readable.getReader();

    try {
      while (this._readLoopActive) {
        const { value, done } = await this.reader.read();
        if (done) break;
        if (value) {
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split(/\r?\n/);
          buffer = lines.pop() || "";
          for (const raw of lines) {
            const line = raw.trim();
            if (line) this._handleLine(line);
          }
        }
      }
    } catch (err) {
      if (this._readLoopActive) {
        this.handleUnexpectedDisconnect(err?.message || "USB serial connection lost.");
      }
    } finally {
      try {
        this.reader?.releaseLock();
      } catch {
        // ignore
      }
      this.reader = null;
    }
  }

  _handleLine(line) {
    this.serialLines = [line, ...this.serialLines].slice(0, 30);
    if (line.startsWith("@@DGO:")) {
      try {
        const msg = JSON.parse(line.slice(6));
        this._handleEvent(msg);
      } catch {
        // ignore partial JSON line
      }
    } else if (line.startsWith("SENSOR_DISCONNECTED")) {
      this.status = { ...this.status, sensor_connected: false };
    } else if (line.startsWith("SENSOR_CONNECTED")) {
      this.status = { ...this.status, sensor_connected: true };
    }
    this.notify();
  }

  _handleEvent(msg) {
    const nowIso = new Date().toISOString();
    if (msg.type === "status") {
      this.status = {
        sensor_connected: Boolean(msg.sensor_connected),
        capacity: msg.capacity ?? 300,
        occupied: Array.isArray(msg.occupied) ? msg.occupied : [],
        normal_slots: Array.isArray(msg.normal_slots) ? msg.normal_slots : [],
        secret_slots: Array.isArray(msg.secret_slots) ? msg.secret_slots : [],
        counts: msg.counts || { normal: 0, secret: 0, invalid: 0 },
      };
    } else if (msg.type === "scan_progress") {
      this.scanStage = msg.stage || "WAITING_FOR_FINGER";
    } else if (msg.type === "scan_result") {
      this.scanStage = msg.unlocked ? "IDENTIFIED" : "RESULT";
      const matchedName = msg.finger_id && this.slotNames[String(msg.finger_id)] ? this.slotNames[String(msg.finger_id)] : "Authorized User";
      this.lastScanResult = { ...msg, user_name: matchedName, ts: Date.now(), created_at: nowIso };
      if (msg.result === "NORMAL") {
        this.appendEvent({
          id: Date.now(),
          user_identifier: matchedName,
          finger_id: msg.finger_id,
          auth_type: "NORMAL",
          result: "ACCESS_GRANTED",
          lock_authorized: true,
          device_name: "DuoGuard Offline USB",
          created_at: nowIso,
        });
      } else if (msg.result === "INVALID" || msg.result === "UNASSIGNED") {
        this.appendEvent({
          id: Date.now(),
          user_identifier: msg.finger_id > 0 ? `Unassigned Slot #${msg.finger_id}` : "Unregistered",
          finger_id: msg.finger_id ?? -1,
          auth_type: "UNKNOWN",
          result: "INVALID_FINGERPRINT",
          lock_authorized: false,
          device_name: "DuoGuard Offline USB",
          created_at: nowIso,
        });
      }
    } else if (msg.type === "duress_log") {
      this.appendEvent({
        id: Date.now(),
        user_identifier: `Secret Slot #${msg.finger_id}`,
        finger_id: msg.finger_id,
        auth_type: "DURESS",
        result: "DENIED_SILENT_DURESS",
        lock_authorized: false,
        device_name: "DuoGuard Offline USB",
        created_at: nowIso,
      });
      this.appendIncident({
        id: Date.now(),
        incident_code: `OFFLINE-INC-${msg.secret_count || 1}`,
        device_id: "duoguard-offline-usb",
        finger_id: msg.finger_id,
        maps_url: "",
        sms_status: "OFFLINE",
        email_status: "OFFLINE",
        review_status: "NEW",
        created_at: nowIso,
        note: msg.message,
      });
    } else if (msg.type === "enroll_progress") {
      this.enrollProgress = msg;
      this.enrollResult = null;
    } else if (msg.type === "enroll_result") {
      this.enrollProgress = null;
      this.enrollResult = msg;
    }
  }
}

export const webSerial = new DuoGuardWebSerial();
