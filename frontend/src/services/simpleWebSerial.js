// Clean Web Serial client (115200 baud, one JSON object per line) for DuoGuard_Simple_Offline.ino

const RECORDS_STORAGE_KEY = "dg_monitor_records_v1";

export function loadSavedRecords() {
  try {
    const raw = localStorage.getItem(RECORDS_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveRecords(records) {
  try {
    localStorage.setItem(RECORDS_STORAGE_KEY, JSON.stringify(records));
  } catch {
    // ignore storage quota errors
  }
}

export function isWebSerialSupported() {
  return typeof navigator !== "undefined" && "serial" in navigator;
}
