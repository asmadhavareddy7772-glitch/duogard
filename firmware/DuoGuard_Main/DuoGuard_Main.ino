/*
 * DuoGuard_Main.ino - Smart Fingerprint Locker & Silent Duress Terminal Firmware
 * Hardware: NodeMCU ESP8266 (ESP-12E) + AS608 (D6/D5 @ 57600) + I2C OLED (D2/D1 @ 0x3C)
 *
 * Features:
 *   1. Scans AS608 capacity & existing occupied slots at boot (preserving existing templates).
 *   2. Syncs UTC clock with Flask GET /api/health and sends HMAC-SHA256 heartbeats.
 *   3. Polls GET /api/device/pending-work for either:
 *        - ENROLL: 2-scan enrollment into an unused slot (refuses occupied slots!)
 *        - SCAN:   Fingerprint scan -> backend classification -> UNLOCK or KEEP_LOCKED
 *   4. Fail-secure lock control: D7 relay/solenoid unlocks ONLY on verified backend "UNLOCK".
 *   5. Neutral OLED messages on duress/denial (never reveals duress detection).
 */

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#include "DuoGuardConfig.h"
#include "DuoGuardCrypto.h"
#include "DuoGuardOled.h"
#include "DuoGuardPortal.h"

class DuoGuardFingerStream : public Stream {
public:
  explicit DuoGuardFingerStream(SoftwareSerial &serial) : _ss(serial) {}
  void begin(long baud) { _ss.begin(baud); }
  int available() override { return _ss.available(); }
  int read() override {
    int b = _ss.read();
    if (b == 0xF7) {
      unsigned long t0 = millis();
      while (!_ss.available() && (millis() - t0 < 5)) { yield(); }
      if (_ss.available() && _ss.peek() == 0x01) return 0xEF;
    }
    return b;
  }
  int peek() override { return _ss.peek(); }
  void flush() override { _ss.flush(); }
  size_t write(uint8_t b) override { return _ss.write(b); }
  size_t write(const uint8_t *buffer, size_t size) override { return _ss.write(buffer, size); }
private:
  SoftwareSerial &_ss;
};

DuoGuardOled oled;
bool oledReady = false;
DuoGuardPortal portal;
uint8_t httpFailStreak = 0;

SoftwareSerial rawFingerSerial(FP_RX_PIN, FP_TX_PIN);
DuoGuardFingerStream fingerStream(rawFingerSerial);
Adafruit_Fingerprint finger = Adafruit_Fingerprint(&fingerStream);
bool sensorReady = false;
uint8_t sensorCommFailStreak = 0;
String sensorStatusStr = "DISCONNECTED";
String sensorDetailStr = "Probing AS608 UART...";
uint16_t sensorCapacity = 300;
String occupiedSlotsJson = "[]";

unsigned long serverBaseTs = 0;
unsigned long syncMillis = 0;
unsigned long lastHeartbeatMs = 0;
unsigned long lastPollMs = 0;
unsigned long lastSensorCheckMs = 0;
unsigned long lastStaAttemptMs = 0;
bool staWasConnected = false;
bool forcedSetupAp = false;
String currentScanStage = "IDLE";
String currentScanMessage = "";
unsigned long lastAutoScanDoneMs = 0;
String activeChallengeId = "";
String lastSubmittedChallengeId = "";
String lastFingerDetectedChId = "";

String serialRxBuf = "";
String pendingUsbWorkJson = "";
bool hasUsbBridgeEventResp = false;
String usbBridgeEventResp = "";

void handleWorkResponseJson(const String &resp);
void pollUsbBridgeSerial();

void updateOled(const char *line1, const char *line2 = "") {
  if (oledReady) oled.showStatus("DUOGUARD LOCKER", line1, line2);
}

void setLockState(bool unlock) {
  if (!LOCK_RELAY_ATTACHED) return;
  pinMode(LOCK_RELAY_PIN, OUTPUT);
  bool level = LOCK_ACTIVE_HIGH ? unlock : !unlock;
  digitalWrite(LOCK_RELAY_PIN, level ? HIGH : LOW);
}

uint32_t currentEpochTs() {
  if (serverBaseTs == 0) return 0;
  return (uint32_t)(serverBaseTs + ((millis() - syncMillis) / 1000UL));
}

long extractJsonLong(const String &json, const char *key) {
  String pattern = String("\"") + key + "\":";
  int idx = json.indexOf(pattern);
  if (idx < 0) return -1;
  idx += pattern.length();
  while (idx < (int)json.length() && (json[idx] == ' ' || json[idx] == '\t')) idx++;
  String num = "";
  while (idx < (int)json.length() && isDigit(json[idx])) num += json[idx++];
  return num.length() > 0 ? (long)num.toInt() : -1;
}

String extractJsonString(const String &json, const char *key) {
  String pattern = String("\"") + key + "\":";
  int idx = json.indexOf(pattern);
  if (idx < 0) return "";
  idx += pattern.length();
  while (idx < (int)json.length() && json[idx] != '"') idx++;
  if (idx >= (int)json.length()) return "";
  int start = idx + 1;
  int end = json.indexOf('"', start);
  if (end < 0) return "";
  return json.substring(start, end);
}

void refreshSensorSlotInventory() {
  if (!sensorReady) {
    occupiedSlotsJson = "[]";
    return;
  }
  if (finger.getParameters() == FINGERPRINT_OK && finger.capacity >= 16 && finger.capacity <= 1000) {
    sensorCapacity = finger.capacity;
  } else {
    sensorCapacity = 300;
  }

  uint16_t expectedTemplates = 65535;
  if (finger.getTemplateCount() == FINGERPRINT_OK) {
    expectedTemplates = finger.templateCount;
  }

  String json = "[";
  uint16_t foundCount = 0;
  for (uint16_t id = 1; id <= sensorCapacity; id++) {
    if (expectedTemplates != 65535 && foundCount >= expectedTemplates) break;
    if (finger.loadModel(id) == FINGERPRINT_OK) {
      if (foundCount > 0) json += ",";
      json += String(id);
      foundCount++;
    }
    portal.handleClients();
    yield();
  }
  json += "]";
  occupiedSlotsJson = json;
  Serial.print("[SENSOR] Capacity=");
  Serial.print(sensorCapacity);
  Serial.print(" | Templates=");
  Serial.print(foundCount);
  Serial.print(" | Occupied=");
  Serial.println(occupiedSlotsJson);
}

bool probeSensorHealth(bool reloadSlotsOnRecover = false) {
  bool prevReady = sensorReady;
  if (finger.verifyPassword()) {
    sensorReady = true;
    sensorCommFailStreak = 0;
    sensorStatusStr = "CONNECTED";
    if (finger.getParameters() == FINGERPRINT_OK && finger.capacity >= 16 && finger.capacity <= 1000) {
      sensorCapacity = finger.capacity;
    }
    sensorDetailStr = String("AS608 ready (cap=") + String(sensorCapacity) + ", UART D6/D5 @ 57600)";
    if (!prevReady && reloadSlotsOnRecover) {
      refreshSensorSlotInventory();
    }
    return true;
  }
  sensorReady = false;
  sensorStatusStr = "DISCONNECTED";
  sensorDetailStr = "AS608 not responding on D6/D5 @ 57600 (check 3.3V, GND, TX/RX)";
  return false;
}

void emitSerialBridge(const char *msgType, const String &jsonData) {
  Serial.print("@@DG:{\"type\":\"");
  Serial.print(msgType);
  Serial.print("\",\"data\":");
  Serial.print(jsonData);
  Serial.println("}");
}

bool ensureServerTarget() {
  if (portal.activeHost.length() > 0) return true;
  if (WiFi.status() != WL_CONNECTED) return false;
  if (portal.isAutoHost()) {
    updateOled("Finding Server...", "UDP Auto-Discovery");
    if (portal.discoverServerUdp(1600)) {
      updateOled("Server Found", portal.activeHost.c_str());
      delay(600);
      return true;
    }
    return false;
  }
  portal.activeHost = String(portal.cfg.serverHost);
  portal.activePort = portal.cfg.serverPort;
  return portal.activeHost.length() > 0;
}

void sendHeartbeat();
void reportScanStatus(const char *stage, const char *msg, const String &chId, const String &jobId);

String formatWifiError(wl_status_t st) {
  if (st == WL_NO_SSID_AVAIL) return "SSID Not Found (2.4GHz?)";
  if (st == WL_CONNECT_FAILED) return "Wrong Password / Auth";
  if (st == WL_IDLE_STATUS) return "Wi-Fi Idle";
  return String("Connect Timeout (") + String((int)st) + ")";
}

void manageNetworkNonBlocking() {
  if (!forcedSetupAp && WiFi.status() == WL_CONNECTED) {
    if (!staWasConnected) {
      staWasConnected = true;
      portal.lastFailureReason = "";
      portal.startWebPortal(false);
      Serial.println("WIFI_CONNECTED");
      Serial.print("IP_ADDRESS: ");
      Serial.println(WiFi.localIP());
      updateOled("Wi-Fi Connected", WiFi.localIP().toString().c_str());
      delay(400);
      ensureServerTarget();
      Serial.println("BACKEND_CONNECTING");
      if (syncClockWithFlask()) {
        Serial.println("BACKEND_CONNECTED");
        sendHeartbeat();
      }
    }
    return;
  }

  if (staWasConnected) {
    staWasConnected = false;
    serverBaseTs = 0;
    activeChallengeId = "";
    Serial.println("[WIFI] Disconnected - opening SoftAP fallback while retrying STA");
  }

  if (!portal.apMode) {
    portal.startWebPortal(true);
    if (portal.hasSavedSsid()) {
      const char *why = portal.lastFailureReason.length() > 0 ? portal.lastFailureReason.c_str() : PORTAL_AP_SSID;
      updateOled("Wi-Fi Reconnecting", why);
    } else {
      updateOled("Wi-Fi Setup AP", PORTAL_AP_SSID);
    }
  }

  unsigned long now = millis();
  // Never run STA channel sweep while user is actively using DuoGuard-Setup
  if (!forcedSetupAp && portal.hasSavedSsid() && !portal.isUserConfiguring() &&
      (lastStaAttemptMs == 0 || (now - lastStaAttemptMs) >= 25000UL)) {
    lastStaAttemptMs = now;
    Serial.print("[WIFI] Retrying SSID in clean STA mode: ");
    Serial.println(portal.cfg.ssid);
    // Temporarily release AP channel lock so ESP8266 can associate on any router channel 1-13
    portal.stopSoftAp();
    WiFi.mode(WIFI_STA);
    WiFi.disconnect();
    delay(80);
    WiFi.begin(portal.cfg.ssid, portal.cfg.password);
    unsigned long retryT0 = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - retryT0 < 10000UL)) {
      if (digitalRead(SETUP_BTN_PIN) == LOW) break;
      delay(150);
      yield();
    }
    if (WiFi.status() != WL_CONNECTED) {
      portal.lastFailureReason = formatWifiError(WiFi.status());
      Serial.println(String("[WIFI] Retry failed: ") + portal.lastFailureReason);
      portal.startWebPortal(true);
      updateOled("DuoGuard-Setup AP", portal.lastFailureReason.c_str());
    }
  }
}

bool syncClockWithFlask() {
  if (!ensureServerTarget()) return false;
  HTTPClient http;
  http.begin(portal.activeHost, portal.activePort, "/api/health");
  int code = http.GET();
  String body = (code > 0) ? http.getString() : "";
  http.end();
  if (code != 200) {
    if (portal.isAutoHost() && ++httpFailStreak >= 3) {
      portal.activeHost = "";
      httpFailStreak = 0;
    }
    return false;
  }
  long ts = extractJsonLong(body, "server_ts");
  if (ts <= 0) return false;
  httpFailStreak = 0;
  serverBaseTs = (unsigned long)ts;
  syncMillis = millis();
  return true;
}

int signedRequest(const char *method, const char *path, const String &body, String &responseOut) {
  if (!ensureServerTarget()) return -101;
  if (serverBaseTs == 0 && !syncClockWithFlask()) return -100;

  String tsStr = String(currentEpochTs());
  String nonce = DuoGuardCrypto::generateNonce();
  String canonical = String(method) + "\n" + String(path) + "\n" + tsStr + "\n" + nonce + "\n" + body;
  String sig = DuoGuardCrypto::computeHmacSha256Hex(String(portal.cfg.deviceSecret), canonical);

  HTTPClient http;
  http.begin(portal.activeHost, portal.activePort, path);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-ID", portal.cfg.deviceId);
  http.addHeader("X-Device-Timestamp", tsStr);
  http.addHeader("X-Device-Nonce", nonce);
  http.addHeader("X-Device-Signature", sig);

  int code = -1;
  if (strcmp(method, "GET") == 0) code = http.GET();
  else if (strcmp(method, "POST") == 0) code = http.POST(body);

  responseOut = (code > 0) ? http.getString() : "";
  http.end();
  if (code <= 0) {
    if (portal.isAutoHost() && ++httpFailStreak >= 3) {
      portal.activeHost = "";
      httpFailStreak = 0;
    }
  } else {
    httpFailStreak = 0;
    if (code == 401 && responseOut.indexOf("timestamp") >= 0) syncClockWithFlask();
  }
  return code;
}

void sendHeartbeat() {
  const char *lockStat = LOCK_RELAY_ATTACHED ? "RELAY_ARMED" : "SIMULATED_NO_ACTUATOR";
#if USB_BRIDGE_MODE
  String wifiStatus = "USB_BRIDGE";
  String wifiSsid = "USB-COM";
  String localIp = "USB-SERIAL";
  int rssi = 0;
#else
  String wifiStatus = (WiFi.status() == WL_CONNECTED) ? "CONNECTED" : "DISCONNECTED";
  String wifiSsid = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";
  String localIp = (WiFi.status() == WL_CONNECTED) ? WiFi.localIP().toString() : "";
  int rssi = (WiFi.status() == WL_CONNECTED) ? WiFi.RSSI() : 0;
#endif

  String payload = String("{\"firmware_version\":\"") + FIRMWARE_VER +
                   "\",\"sensor_status\":\"" + sensorStatusStr +
                   "\",\"sensor_detail\":\"" + sensorDetailStr +
                   "\",\"scan_stage\":\"" + currentScanStage +
                   "\",\"scan_message\":\"" + currentScanMessage +
                   "\",\"oled_status\":\"" + (oledReady ? "OK" : "ERROR") +
                   "\",\"wifi_status\":\"" + wifiStatus +
                   "\",\"wifi_ssid\":\"" + wifiSsid +
                   "\",\"wifi_rssi\":" + String(rssi) +
                   ",\"local_ip\":\"" + localIp +
                   "\",\"lock_mechanism_status\":\"" + lockStat +
                   "\",\"sensor_capacity\":" + String(sensorCapacity) +
                   ",\"occupied_slots\":" + occupiedSlotsJson + "}";
  String resp;
  emitSerialBridge("heartbeat", payload);
#if !USB_BRIDGE_MODE
  if (WiFi.status() == WL_CONNECTED) {
    signedRequest("POST", "/api/device/heartbeat", payload, resp);
  }
#endif
}

void reportScanStatus(const char *stage, const char *msg, const String &chId, const String &jobId) {
  currentScanStage = String(stage);
  currentScanMessage = String(msg);
#if USB_BRIDGE_MODE
  String wifiStatus = "USB_BRIDGE";
#else
  if (WiFi.status() != WL_CONNECTED) return;
  String wifiStatus = (WiFi.status() == WL_CONNECTED) ? "CONNECTED" : "DISCONNECTED";
#endif

  String payload = String("{\"sensor_status\":\"") + sensorStatusStr +
                   "\",\"sensor_detail\":\"" + sensorDetailStr +
                   "\",\"wifi_status\":\"" + wifiStatus +
                   "\",\"scan_stage\":\"" + currentScanStage +
                   "\",\"scan_message\":\"" + currentScanMessage + "\"";
  if (chId.length() > 0) payload += String(",\"challenge_id\":\"") + chId + "\"";
  if (jobId.length() > 0) payload += String(",\"job_id\":\"") + jobId + "\"";
  payload += "}";

  emitSerialBridge("scan_status", payload);
#if !USB_BRIDGE_MODE
  String resp;
  signedRequest("POST", "/api/device/scan-status", payload, resp);
#endif
}

void waitForFingerRemoval() {
  unsigned long start = millis();
  while (millis() - start < 4000) {
    if (finger.getImage() == FINGERPRINT_NOFINGER) break;
    portal.handleClients();
    delay(80);
    yield();
  }
}

bool captureStep(uint8_t slot, const char *oledLine, unsigned long timeoutMs, const String &jobId, const char *detectStage) {
  updateOled(oledLine, "Keep finger steady");
  unsigned long start = millis();
  uint8_t errStreak = 0;
  while (millis() - start < timeoutMs) {
#if !USB_BRIDGE_MODE
    portal.handleClients();
#else
    pollUsbBridgeSerial();
#endif
    uint8_t p = finger.getImage();
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      if (++errStreak < 4) {
        delay(40);
        continue;
      }
      sensorReady = false;
      sensorStatusStr = "COMM_ERROR";
      sensorDetailStr = "AS608 communication error during enrollment";
      reportScanStatus("SENSOR_COMM_ERROR", "Sensor communication error during enrollment", "", jobId);
      return false;
    }
    errStreak = 0;
    if (p == FINGERPRINT_OK) {
      reportScanStatus(detectStage, "Finger detected - processing template", "", jobId);
      if (finger.image2Tz(slot) == FINGERPRINT_OK) return true;
      updateOled("Image Unclear", "Press again...");
      waitForFingerRemoval();
      delay(600);
      updateOled(oledLine, "Keep finger steady");
    }
    delay(80);
    yield();
  }
  return false;
}

void handleEnrollmentJob(const String &jobId, uint16_t fingerId) {
  String errMsg = "";
  bool ok = false;

  if (!probeSensorHealth(false)) {
    errMsg = sensorDetailStr;
    reportScanStatus(sensorStatusStr.c_str(), errMsg.c_str(), "", jobId);
  } else if (finger.loadModel(fingerId) == FINGERPRINT_OK) {
    errMsg = "Slot already occupied on sensor; overwrite blocked";
  } else {
    char slotTitle[24];
    snprintf(slotTitle, sizeof(slotTitle), "Enroll Slot #%u", fingerId);
    updateOled(slotTitle, "Place finger (1/2)");
    reportScanStatus("WAIT_SCAN_1", "Scan 1/2: Place finger firmly on AS608 sensor...", "", jobId);

    if (!captureStep(1, "Scan 1/2", 30000, jobId, "FINGER_DETECTED")) {
      errMsg = sensorReady ? "Scan 1/2 timed out" : sensorDetailStr;
    } else {
      updateOled("Lift Finger", "Wait...");
      reportScanStatus("SCAN_1_OK_LIFT", "Scan 1/2 captured! Lift your finger...", "", jobId);
      waitForFingerRemoval();
      delay(500);

      reportScanStatus("WAIT_SCAN_2", "Scan 2/2: Place the same finger again...", "", jobId);
      if (!captureStep(2, "Scan 2/2", 30000, jobId, "CREATING_MODEL")) {
        errMsg = sensorReady ? "Scan 2/2 timed out" : sensorDetailStr;
      } else if (finger.createModel() != FINGERPRINT_OK) {
        errMsg = "Two scans did not match";
      } else if (finger.storeModel(fingerId) != FINGERPRINT_OK) {
        errMsg = "Sensor failed storing template";
      } else if (finger.loadModel(fingerId) != FINGERPRINT_OK) {
        errMsg = "Template verification failed";
      } else {
        ok = true;
        refreshSensorSlotInventory();
      }
      waitForFingerRemoval();
    }
  }

  currentScanStage = "IDLE";
  currentScanMessage = "";
  String body = String("{\"job_id\":\"") + jobId +
                "\",\"status\":\"" + (ok ? "COMPLETED" : "FAILED") +
                "\",\"occupied_slots\":" + occupiedSlotsJson +
                ",\"error_message\":\"" + errMsg + "\"}";
  emitSerialBridge("enrollment_result", body);
#if !USB_BRIDGE_MODE
  String resp;
  signedRequest("POST", "/api/device/enrollment-result", body, resp);
#endif
  updateOled(ok ? "Enroll Complete" : "Enroll Failed", ok ? "Slot synced" : errMsg.c_str());
  delay(1500);
  updateOled("Locker Standby", USB_BRIDGE_MODE ? "USB Bridge Ready" : "Online & Armed");
}

void submitScanResult(const String &challengeId, int fingerId, int confidence) {
  if (challengeId != "AUTO" && challengeId == lastSubmittedChallengeId) {
    activeChallengeId = "";
    return;
  }
  if (challengeId != "AUTO") lastSubmittedChallengeId = challengeId;

  String eventUuid = DuoGuardCrypto::generateNonce();
  String payload = String("{\"challenge_id\":\"") + challengeId +
                   "\",\"finger_id\":" + String(fingerId) +
                   ",\"confidence\":" + String(confidence) +
                   ",\"event_uuid\":\"" + eventUuid + "\"}";

  Serial.println("EVENT_SENT");
  String resp;
  int code = -1;
#if USB_BRIDGE_MODE
  hasUsbBridgeEventResp = false;
  usbBridgeEventResp = "";
  emitSerialBridge("fingerprint_event", payload);
  unsigned long waitStart = millis();
  while (!hasUsbBridgeEventResp && (millis() - waitStart < 15000UL)) {
    pollUsbBridgeSerial();
    delay(25);
    yield();
  }
  if (hasUsbBridgeEventResp) {
    code = 200;
    resp = usbBridgeEventResp;
  }
#else
  for (int i = 0; i < 2; i++) {
    code = signedRequest("POST", "/api/device/fingerprint-event", payload, resp);
    if (code > 0) break;
    delay(250);
  }
#endif

  if (code == 200) {
    Serial.println("EVENT_ACCEPTED");
    String lockCmd = extractJsonString(resp, "lock_command");
    String oledMsg = extractJsonString(resp, "oled_message");
    if (lockCmd == "UNLOCK") {
      currentScanStage = "IDENTIFIED";
      currentScanMessage = "Finger verified - Access Granted";
      updateOled("ACCESS GRANTED", "Locker Unlocked");
      setLockState(true);
      delay(LOCK_OPEN_MS);
      setLockState(false);
    } else {
      setLockState(false);
      currentScanStage = (fingerId < 0) ? "NOT_REGISTERED" : "COMPLETED";
      updateOled(oledMsg.length() ? oledMsg.c_str() : "Scan Complete", "Locker Secured");
      delay(1600);
    }
  } else {
    Serial.print("EVENT_FAILED: http_code=");
    Serial.println(code);
    // Fail securely: never unlock on backend/network error or duplicate rejection
    setLockState(false);
    updateOled(USB_BRIDGE_MODE ? "Bridge Timeout" : "Backend Error", "Locker Secured");
    delay(1400);
  }

  waitForFingerRemoval();
  lastAutoScanDoneMs = millis();
  activeChallengeId = "";
  lastFingerDetectedChId = "";
  currentScanStage = "IDLE";
  currentScanMessage = "";
  updateOled("Locker Standby", USB_BRIDGE_MODE ? "USB Bridge Ready" : "Online & Armed");
  sendHeartbeat();
}

void scanFingerForChallenge() {
  String targetCh = activeChallengeId.length() > 0 ? activeChallengeId : "AUTO";
  if (targetCh != "AUTO" && targetCh == lastSubmittedChallengeId) return;
  if (targetCh == "AUTO" && (millis() - lastAutoScanDoneMs < 2000UL)) return;

  if (!sensorReady) {
    probeSensorHealth(true);
    if (!sensorReady) {
      if (targetCh != "AUTO") {
        reportScanStatus("SENSOR_DISCONNECTED", sensorDetailStr.c_str(), targetCh, "");
      }
      updateOled("Sensor Offline", "Check D6/D5 wires");
      delay(400);
      return;
    }
  }

  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) {
    sensorCommFailStreak = 0;
    return;
  }
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    if (++sensorCommFailStreak < 3) {
      delay(40);
      return;
    }
    sensorReady = false;
    sensorStatusStr = "COMM_ERROR";
    sensorDetailStr = "AS608 packet error on UART (check D6/D5 & 3.3V power)";
    reportScanStatus("SENSOR_COMM_ERROR", sensorDetailStr.c_str(), targetCh == "AUTO" ? "" : targetCh, "");
    Serial.println("SENSOR_COMM_ERROR: Packet receive error");
    updateOled("Comm Error", "Check AS608 UART");
    delay(500);
    return;
  }
  if (p != FINGERPRINT_OK) return;
  sensorCommFailStreak = 0;

  Serial.println("FINGER_DETECTED");
  if (lastFingerDetectedChId != targetCh) {
    lastFingerDetectedChId = targetCh;
    reportScanStatus("FINGER_DETECTED", "Finger detected - verifying template...", targetCh == "AUTO" ? "" : targetCh, "");
  }
  updateOled("Finger Detected", "Verifying...");

  if (finger.image2Tz(1) != FINGERPRINT_OK) {
    reportScanStatus("WAITING_FOR_FINGER", "Image unclear - hold finger flat & steady", targetCh == "AUTO" ? "" : targetCh, "");
    updateOled("Scan Unclear", "Try again");
    waitForFingerRemoval();
    delay(500);
    updateOled(targetCh == "AUTO" ? "Locker Standby" : "Ready to Scan", targetCh == "AUTO" ? "Online & Armed" : "Place finger now");
    return;
  }

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    Serial.println("FINGERPRINT_MATCHED");
    Serial.print("FINGERPRINT_ID: ");
    Serial.println(finger.fingerID);
    reportScanStatus("IDENTIFIED", "Finger identified - authorizing with backend...", targetCh == "AUTO" ? "" : targetCh, "");
    submitScanResult(targetCh, (int)finger.fingerID, (int)finger.confidence);
  } else if (p == FINGERPRINT_NOTFOUND) {
    Serial.println("FINGERPRINT_UNKNOWN (not registered)");
    reportScanStatus("NOT_REGISTERED", "Finger not registered", targetCh == "AUTO" ? "" : targetCh, "");
    submitScanResult(targetCh, -1, 0);
  } else {
    sensorReady = false;
    sensorStatusStr = "COMM_ERROR";
    sensorDetailStr = "AS608 search error (UART communication failure)";
    reportScanStatus("SENSOR_COMM_ERROR", sensorDetailStr.c_str(), targetCh == "AUTO" ? "" : targetCh, "");
    updateOled("Sensor Error", "Try again");
    waitForFingerRemoval();
    updateOled(targetCh == "AUTO" ? "Locker Standby" : "Ready to Scan", targetCh == "AUTO" ? "Online & Armed" : "Place finger now");
  }
}

void handleWorkResponseJson(const String &resp) {
  String workType = extractJsonString(resp, "work_type");
  if (workType == "ENROLL") {
    activeChallengeId = "";
    String jobId = extractJsonString(resp, "job_id");
    long fid = extractJsonLong(resp, "finger_id");
    if (jobId.length() > 0 && fid >= 1) {
      handleEnrollmentJob(jobId, (uint16_t)fid);
    }
  } else if (workType == "SCAN") {
    String chId = extractJsonString(resp, "challenge_id");
    if (chId != activeChallengeId && chId != lastSubmittedChallengeId) {
      activeChallengeId = chId;
      lastFingerDetectedChId = "";
      if (probeSensorHealth(true)) {
        reportScanStatus("WAITING_FOR_FINGER", "Sensor ready - waiting for finger...", activeChallengeId, "");
        updateOled("Ready to Scan", "Place finger now");
      } else {
        reportScanStatus("SENSOR_DISCONNECTED", sensorDetailStr.c_str(), activeChallengeId, "");
        updateOled("Sensor Offline", "Check AS608");
      }
    }
  } else {
    if (activeChallengeId.length() > 0) {
      activeChallengeId = "";
      currentScanStage = "IDLE";
      currentScanMessage = "";
    }
    updateOled("Locker Standby", sensorReady ? (USB_BRIDGE_MODE ? "USB Bridge Ready" : "Online & Armed") : "Sensor Offline");
  }
}

void pollUsbBridgeSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\r') continue;
    if (c == '\n') {
      String line = serialRxBuf;
      serialRxBuf = "";
      line.trim();
      if (line.startsWith("@@DG_EVENT_RESP:")) {
        usbBridgeEventResp = line.substring(16);
        hasUsbBridgeEventResp = true;
      } else if (line.startsWith("@@DG_WORK:")) {
        pendingUsbWorkJson = line.substring(10);
      } else if (line == "@@DG_PING") {
        sendHeartbeat();
      }
    } else if (serialRxBuf.length() < 512) {
      serialRxBuf += c;
    }
  }
}

void pollPendingWork() {
  String resp;
  int code = signedRequest("GET", "/api/device/pending-work", "", resp);
  if (code <= 0) {
    if (httpFailStreak >= 2) {
      updateOled("Server Offline", "Retrying Flask...");
    }
    return;
  }
  if (code != 200) return;
  handleWorkResponseJson(resp);
}

void setup() {
  setLockState(false); // Fail-secure at boot
  pinMode(SETUP_BTN_PIN, INPUT_PULLUP);
  Serial.begin(115200);
  delay(400);
  Serial.println("BOOT_OK");
  Serial.println("SENSOR_INITIALIZING");
  WiFi.persistent(false);
  WiFi.disconnect();
  delay(80);

#if USB_BRIDGE_MODE
  WiFi.mode(WIFI_OFF);
  delay(10);
  Serial.println("USB_BRIDGE_MODE_ACTIVE");
#else
  portal.begin();
#endif

  oledReady = oled.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  updateOled("DuoGuard Starting", "Initializing...");

  fingerStream.begin(FP_BAUD_RATE);
  digitalWrite(FP_TX_PIN, HIGH);
  delay(120);
  fingerStream.flush();
  for (int i = 0; i < 3; i++) {
    if (probeSensorHealth(false)) break;
    delay(100);
  }

  if (sensorReady) {
    Serial.println("SENSOR_CONNECTED");
    updateOled("Sensor Ready", "Reading slots...");
    refreshSensorSlotInventory();
    Serial.println("WAITING_FOR_FINGER");
    updateOled("Locker Standby", USB_BRIDGE_MODE ? "USB Bridge Ready" : "Sensor Ready");
  } else {
    Serial.println(String("SENSOR_ERROR: ") + sensorDetailStr);
    updateOled("Sensor Offline", "Check D6/D5/3V3");
  }

#if USB_BRIDGE_MODE
  sendHeartbeat();
#else
  // Non-blocking Wi-Fi start (joins saved SSID within 14s if reachable, else opens SoftAP + keeps retrying)
  if (portal.hasSavedSsid()) {
    Serial.println("WIFI_CONNECTING");
    updateOled("Connecting Wi-Fi...", portal.cfg.ssid);
    WiFi.mode(WIFI_STA);
    WiFi.disconnect();
    delay(80);
    WiFi.begin(portal.cfg.ssid, portal.cfg.password);
    unsigned long t0 = millis();
    while (WiFi.status() != WL_CONNECTED && (millis() - t0 < 14000UL)) {
      delay(200);
      yield();
    }
    if (WiFi.status() != WL_CONNECTED) {
      portal.lastFailureReason = formatWifiError(WiFi.status());
      Serial.println(String("[WIFI] Boot failed: ") + portal.lastFailureReason);
      lastStaAttemptMs = millis();
    }
  }
  manageNetworkNonBlocking();
#endif
}

void loop() {
#if USB_BRIDGE_MODE
  pollUsbBridgeSerial();
  if (pendingUsbWorkJson.length() > 0) {
    String work = pendingUsbWorkJson;
    pendingUsbWorkJson = "";
    handleWorkResponseJson(work);
  }

  unsigned long now = millis();
  if (activeChallengeId.length() == 0 && (now - lastSensorCheckMs >= 4000UL)) {
    lastSensorCheckMs = now;
    bool prev = sensorReady;
    probeSensorHealth(true);
    if (prev != sensorReady) {
      sendHeartbeat();
    }
  }
  if (now - lastHeartbeatMs >= 4000UL) {
    lastHeartbeatMs = now;
    sendHeartbeat();
  }
  scanFingerForChallenge();
  delay(40);
  yield();
#else
  // Hold NodeMCU FLASH button (D3) ~2s anytime to open DuoGuard-Setup portal
  if (digitalRead(SETUP_BTN_PIN) == LOW) {
    unsigned long heldStart = millis();
    while (digitalRead(SETUP_BTN_PIN) == LOW && (millis() - heldStart < 2000)) {
      delay(50);
      yield();
    }
    if (millis() - heldStart >= 1800) {
      forcedSetupAp = true;
      staWasConnected = false;
      portal.startWebPortal(true);
      updateOled("Wi-Fi Setup AP", PORTAL_AP_SSID);
    }
  }

  manageNetworkNonBlocking();
  portal.handleClients();

  unsigned long now = millis();
  // Periodic AS608 health check when idle or recovering from disconnect
  if (activeChallengeId.length() == 0 && (now - lastSensorCheckMs >= 4000UL)) {
    lastSensorCheckMs = now;
    bool prev = sensorReady;
    probeSensorHealth(true);
    if (prev != sensorReady && WiFi.status() == WL_CONNECTED) {
      sendHeartbeat();
    }
  }

  if (WiFi.status() == WL_CONNECTED) {
    if (now - lastHeartbeatMs >= 5000UL) {
      lastHeartbeatMs = now;
      sendHeartbeat();
    }
    if (now - lastPollMs >= POLL_INTERVAL_MS) {
      lastPollMs = now;
      pollPendingWork();
    }
    // Always scan physical AS608 (either active website challenge or direct AUTO scan)
    scanFingerForChallenge();
    delay(60);
  } else {
    delay(30);
  }
  yield();
#endif
}

