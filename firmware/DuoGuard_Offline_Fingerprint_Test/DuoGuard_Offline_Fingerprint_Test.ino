/*
 * DuoGuard_Offline_Fingerprint_Test.ino
 * Emergency Standalone Offline Firmware (NO Wi-Fi, NO IP, NO Backend Server)
 *
 * Verified Physical Hardware Wiring:
 *   - NodeMCU ESP-12E powered over USB
 *   - AS608 Optical Sensor (3.3V, GND):
 *       Sensor TX -> NodeMCU D6 (GPIO12, SoftwareSerial RX)
 *       Sensor RX -> NodeMCU D5 (GPIO14, SoftwareSerial TX) @ 57600 baud
 *   - I2C OLED (0x3C):
 *       SDA -> NodeMCU D2 (GPIO4)
 *       SCL -> NodeMCU D1 (GPIO5)
 *   - Optional Lock Relay / Actuator on D7 (LOCK_RELAY_ATTACHED = false unless wired & verified)
 *
 * Works with BOTH:
 *   1. Arduino IDE Serial Monitor (115200 baud)
 *   2. DuoGuard Local React Website via Chrome/Edge Web Serial API (no Flask needed)
 *
 * Serial Commands (115200 baud, newline terminated):
 *   STATUS
 *   ENROLL_NORMAL:<slot>   (use 0 to pick first unused slot automatically)
 *   ENROLL_SECRET:<slot>   (use 0 to pick first unused slot automatically)
 *   SET_ROLE:<slot>:<NORMAL|SECRET|NONE>
 */

#include <Arduino.h>
#include <EEPROM.h>
#include <ESP8266WiFi.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#include "DuoGuardOled.h"

#define FP_RX_PIN            D6
#define FP_TX_PIN            D5
#define FP_BAUD_RATE         57600
#define OLED_SDA_PIN         D2
#define OLED_SCL_PIN         D1
#define LOCK_RELAY_PIN       D7
#define LOCK_RELAY_ATTACHED  false
#define LOCK_ACTIVE_HIGH     true
#define LOCK_OPEN_MS         4000UL

static const uint8_t ROLE_NONE   = 0;
static const uint8_t ROLE_NORMAL = 1;
static const uint8_t ROLE_SECRET = 2;

struct OfflineConfigStore {
  uint32_t magic;
  uint16_t version;
  uint8_t roles[301];
  uint32_t normalEvents;
  uint32_t secretEvents;
  uint32_t invalidEvents;
  uint32_t checksum;
};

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

SoftwareSerial rawFingerSerial(FP_RX_PIN, FP_TX_PIN);
DuoGuardFingerStream fingerStream(rawFingerSerial);
Adafruit_Fingerprint finger = Adafruit_Fingerprint(&fingerStream);

OfflineConfigStore store;
bool sensorReady = false;
uint16_t sensorCapacity = 300;
bool occupiedMap[301];
unsigned long lastSensorHealthMs = 0;
String serialCmdBuf = "";

uint32_t calcChecksum(const OfflineConfigStore &s) {
  const uint8_t *p = (const uint8_t *)&s;
  size_t len = sizeof(OfflineConfigStore) - sizeof(uint32_t);
  uint32_t h = 2166136261UL;
  for (size_t i = 0; i < len; i++) {
    h ^= p[i];
    h *= 16777619UL;
  }
  return h;
}

void saveStore() {
  store.magic = 0x444F4631UL;
  store.version = 1;
  store.checksum = calcChecksum(store);
  EEPROM.put(0, store);
  EEPROM.commit();
}

void loadStore() {
  EEPROM.begin(1024);
  EEPROM.get(0, store);
  if (store.magic != 0x444F4631UL || store.version != 1 || store.checksum != calcChecksum(store)) {
    memset(&store, 0, sizeof(store));
    saveStore();
  }
}

void updateOled(const char *line1, const char *line2 = "") {
  if (oledReady) oled.showStatus("DUOGUARD OFFLINE", line1, line2);
}

void setLockState(bool unlock) {
  if (!LOCK_RELAY_ATTACHED) return;
  pinMode(LOCK_RELAY_PIN, OUTPUT);
  bool level = LOCK_ACTIVE_HIGH ? unlock : !unlock;
  digitalWrite(LOCK_RELAY_PIN, level ? HIGH : LOW);
}

void emitJson(const String &json) {
  Serial.print("@@DGO:");
  Serial.println(json);
}

void refreshOccupiedSlots() {
  memset(occupiedMap, 0, sizeof(occupiedMap));
  if (!sensorReady) return;

  if (finger.getParameters() == FINGERPRINT_OK && finger.capacity >= 16 && finger.capacity <= 300) {
    sensorCapacity = finger.capacity;
  } else {
    sensorCapacity = 300;
  }

  uint16_t expected = 65535;
  if (finger.getTemplateCount() == FINGERPRINT_OK) {
    expected = finger.templateCount;
  }

  uint16_t found = 0;
  for (uint16_t id = 1; id <= sensorCapacity; id++) {
    if (expected != 65535 && found >= expected) break;
    if (finger.loadModel(id) == FINGERPRINT_OK) {
      occupiedMap[id] = true;
      found++;
    }
    yield();
  }
}

void emitFullStatus() {
  String occ = "[";
  String norm = "[";
  String sec = "[";
  bool fOcc = true, fNorm = true, fSec = true;

  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (occupiedMap[id]) {
      if (!fOcc) occ += ",";
      occ += String(id);
      fOcc = false;
    }
    if (store.roles[id] == ROLE_NORMAL) {
      if (!fNorm) norm += ",";
      norm += String(id);
      fNorm = false;
    } else if (store.roles[id] == ROLE_SECRET) {
      if (!fSec) sec += ",";
      sec += String(id);
      fSec = false;
    }
  }
  occ += "]";
  norm += "]";
  sec += "]";

  Serial.print("[STATUS] Sensor=");
  Serial.print(sensorReady ? "CONNECTED" : "DISCONNECTED");
  Serial.print(" | Capacity=");
  Serial.print(sensorCapacity);
  Serial.print(" | SensorOccupied=");
  Serial.print(occ);
  Serial.print(" | NormalIDs=");
  Serial.println(norm);

  String json = String("{\"type\":\"status\",\"sensor_connected\":") +
                (sensorReady ? "true" : "false") +
                ",\"mode\":\"OFFLINE_USB\",\"capacity\":" + String(sensorCapacity) +
                ",\"occupied\":" + occ +
                ",\"normal_slots\":" + norm +
                ",\"secret_slots\":" + sec +
                ",\"counts\":{\"normal\":" + String(store.normalEvents) +
                ",\"secret\":" + String(store.secretEvents) +
                ",\"invalid\":" + String(store.invalidEvents) + "}}";
  emitJson(json);
}

bool probeSensor(bool reloadSlotsIfRecovered) {
  bool wasReady = sensorReady;
  if (finger.verifyPassword()) {
    sensorReady = true;
    if (!wasReady && reloadSlotsIfRecovered) {
      Serial.println("SENSOR_CONNECTED");
      refreshOccupiedSlots();
      emitFullStatus();
      updateOled("Sensor Ready", "Place finger now");
    }
    return true;
  }
  sensorReady = false;
  if (wasReady) {
    Serial.println("SENSOR_DISCONNECTED: AS608 not responding on D6/D5 @ 57600");
    emitFullStatus();
    updateOled("Sensor Offline", "Check D6/D5/3V3");
  }
  return false;
}

uint16_t findFirstUnusedSlot() {
  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (!occupiedMap[id] && store.roles[id] == ROLE_NONE) return id;
  }
  return 0;
}

void waitForFingerRemoval() {
  unsigned long start = millis();
  while (millis() - start < 4000) {
    if (finger.getImage() == FINGERPRINT_NOFINGER) break;
    delay(80);
    yield();
  }
}

bool captureEnrollStep(uint8_t bufSlot, const char *stepLabel, uint8_t role, uint16_t fid) {
  updateOled(stepLabel, "Place finger now");
  unsigned long start = millis();
  while (millis() - start < 30000UL) {
    uint8_t p = finger.getImage();
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      probeSensor(false);
      return false;
    }
    if (p == FINGERPRINT_OK) {
      emitJson(String("{\"type\":\"enroll_progress\",\"finger_id\":") + String(fid) +
               ",\"role\":\"" + (role == ROLE_SECRET ? "SECRET" : "NORMAL") +
               "\",\"step\":\"" + String(stepLabel) + "_CAPTURED\",\"message\":\"" + String(stepLabel) + " image captured\"}");
      if (finger.image2Tz(bufSlot) == FINGERPRINT_OK) return true;
      updateOled("Image Unclear", "Press again...");
      waitForFingerRemoval();
      delay(400);
      updateOled(stepLabel, "Place finger now");
    }
    delay(80);
    yield();
  }
  return false;
}

void runEnrollment(uint8_t role, uint16_t requestedId) {
  const char *roleLabel = (role == ROLE_SECRET) ? "SECRET" : "NORMAL";
  if (!probeSensor(true)) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"role\":\"") + roleLabel +
             "\",\"error\":\"Sensor disconnected. Check AS608 D6/D5/3.3V.\"}");
    return;
  }

  refreshOccupiedSlots();
  uint16_t targetId = (requestedId == 0) ? findFirstUnusedSlot() : requestedId;
  if (targetId < 1 || targetId > sensorCapacity || targetId > 300) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"role\":\"") + roleLabel +
             "\",\"error\":\"No valid unused slot available.\"}");
    return;
  }

  if (occupiedMap[targetId] || finger.loadModel(targetId) == FINGERPRINT_OK) {
    occupiedMap[targetId] = true;
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel + "\",\"error\":\"Slot already occupied on AS608 sensor. Pick an unused ID.\"}");
    return;
  }

  Serial.print(role == ROLE_SECRET ? "[SECRET ENROLL] Slot #" : "[NORMAL ENROLL] Slot #");
  Serial.println(targetId);

  emitJson(String("{\"type\":\"enroll_progress\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"step\":\"WAIT_SCAN_1\",\"message\":\"Scan 1/2: Place your finger on the sensor.\"}");
  if (!captureEnrollStep(1, "Scan 1/2", role, targetId)) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel + "\",\"error\":\"Scan 1/2 timed out or sensor failed.\"}");
    updateOled("Sensor Ready", "Place finger now");
    return;
  }

  updateOled("Lift Finger", "Wait...");
  emitJson(String("{\"type\":\"enroll_progress\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"step\":\"LIFT_FINGER\",\"message\":\"Scan 1/2 captured! Lift finger, then place again for Scan 2/2.\"}");
  waitForFingerRemoval();
  delay(500);

  emitJson(String("{\"type\":\"enroll_progress\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"step\":\"WAIT_SCAN_2\",\"message\":\"Scan 2/2: Place the same finger again.\"}");
  if (!captureEnrollStep(2, "Scan 2/2", role, targetId)) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel + "\",\"error\":\"Scan 2/2 timed out.\"}");
    updateOled("Sensor Ready", "Place finger now");
    return;
  }

  if (finger.createModel() != FINGERPRINT_OK) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel + "\",\"error\":\"Two scans did not match. Try again.\"}");
    waitForFingerRemoval();
    updateOled("Sensor Ready", "Place finger now");
    return;
  }

  if (finger.storeModel(targetId) != FINGERPRINT_OK || finger.loadModel(targetId) != FINGERPRINT_OK) {
    emitJson(String("{\"type\":\"enroll_result\",\"ok\":false,\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel + "\",\"error\":\"AS608 failed storing or verifying template.\"}");
    waitForFingerRemoval();
    updateOled("Sensor Ready", "Place finger now");
    return;
  }

  occupiedMap[targetId] = true;
  store.roles[targetId] = role;
  saveStore();
  waitForFingerRemoval();

  Serial.print("[ENROLLED OK] Slot #");
  Serial.println(targetId);
  updateOled("Enroll Success", (String("Slot #") + String(targetId)).c_str());
  emitJson(String("{\"type\":\"enroll_result\",\"ok\":true,\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"message\":\"Stored & verified slot #" + String(targetId) + " inside sensor.\"}");
  emitFullStatus();
  delay(1200);
  updateOled("Sensor Ready", "Place finger now");
}

void processSerialLine(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;
  if (cmd.equalsIgnoreCase("STATUS") || cmd.equalsIgnoreCase("PING")) {
    probeSensor(true);
    emitFullStatus();
  } else if (cmd.startsWith("ENROLL_NORMAL")) {
    int colon = cmd.indexOf(':');
    uint16_t slot = (colon > 0) ? (uint16_t)cmd.substring(colon + 1).toInt() : 0;
    runEnrollment(ROLE_NORMAL, slot);
  } else if (cmd.startsWith("ENROLL_SECRET")) {
    int colon = cmd.indexOf(':');
    uint16_t slot = (colon > 0) ? (uint16_t)cmd.substring(colon + 1).toInt() : 0;
    runEnrollment(ROLE_SECRET, slot);
  } else if (cmd.startsWith("SET_ROLE:")) {
    // Format: SET_ROLE:<id>:<NORMAL|SECRET|NONE>
    int first = cmd.indexOf(':');
    int second = cmd.indexOf(':', first + 1);
    if (second > first) {
      uint16_t fid = (uint16_t)cmd.substring(first + 1, second).toInt();
      String r = cmd.substring(second + 1);
      r.trim();
      r.toUpperCase();
      if (fid >= 1 && fid <= 300) {
        if (r == "NORMAL") store.roles[fid] = ROLE_NORMAL;
        else if (r == "SECRET" || r == "DURESS") store.roles[fid] = ROLE_SECRET;
        else store.roles[fid] = ROLE_NONE;
        saveStore();
        emitFullStatus();
      }
    }
  }
}

void checkSerialCommands() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (serialCmdBuf.length() > 0) {
        processSerialLine(serialCmdBuf);
        serialCmdBuf = "";
      }
    } else if (serialCmdBuf.length() < 96) {
      serialCmdBuf += c;
    }
  }
}

void scanLiveFinger() {
  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) return;
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    probeSensor(false);
    return;
  }
  if (p != FINGERPRINT_OK) return;

  Serial.println("FINGER_DETECTED");
  emitJson("{\"type\":\"scan_progress\",\"stage\":\"FINGER_DETECTED\",\"message\":\"Finger detected - verifying...\"}");
  updateOled("Finger Detected", "Verifying...");

  if (finger.image2Tz(1) != FINGERPRINT_OK) {
    Serial.println("[SCAN] Unclear image - try again");
    emitJson("{\"type\":\"scan_progress\",\"stage\":\"WAITING_FOR_FINGER\",\"message\":\"Image unclear - press finger flat and try again.\"}");
    updateOled("Scan Unclear", "Try again");
    waitForFingerRemoval();
    delay(500);
    updateOled("Sensor Ready", "Place finger now");
    return;
  }

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    uint16_t fid = finger.fingerID;
    uint16_t conf = finger.confidence;
    uint8_t role = (fid <= 300) ? store.roles[fid] : ROLE_NONE;

    Serial.println("FINGERPRINT_MATCHED");
    Serial.print("FINGERPRINT_ID: ");
    Serial.println(fid);

    if (role == ROLE_NORMAL) {
      store.normalEvents++;
      saveStore();
      Serial.println("RESULT: NORMAL - Fingerprint Recognized - Locker UNLOCKED");
      updateOled("ACCESS GRANTED", "Fingerprint OK");
      emitJson(String("{\"type\":\"scan_result\",\"result\":\"NORMAL\",\"finger_id\":") + String(fid) +
               ",\"confidence\":" + String(conf) +
               ",\"unlocked\":true,\"headline\":\"ACCESS GRANTED\",\"message\":\"Fingerprint Recognized\"}");
      setLockState(true);
      delay(LOCK_OPEN_MS);
      setLockState(false);
    } else if (role == ROLE_SECRET) {
      store.secretEvents++;
      saveStore();
      setLockState(false);
      // Public display remains neutral and locked; secret event is logged separately
      Serial.println("RESULT: Verification incomplete (locker remains LOCKED)");
      updateOled("Scan Complete", "Locker Secured");
      emitJson("{\"type\":\"scan_result\",\"result\":\"DENIED\",\"unlocked\":false,\"headline\":\"DUOGUARD\",\"message\":\"Verification incomplete. Please try again.\"}");
      emitJson(String("{\"type\":\"duress_log\",\"finger_id\":") + String(fid) +
               ",\"secret_count\":" + String(store.secretEvents) +
               ",\"message\":\"Secret fingerprint recognized (offline mode: locker locked, no SMS/Email sent)\"}");
      delay(1500);
    } else {
      // Matched an unclassified/unassigned sensor template
      store.invalidEvents++;
      saveStore();
      setLockState(false);
      Serial.println("RESULT: Invalid Fingerprint (slot not assigned in DuoGuard)");
      updateOled("Invalid Finger", "Assign role in UI");
      emitJson(String("{\"type\":\"scan_result\",\"result\":\"UNASSIGNED\",\"finger_id\":") + String(fid) +
               ",\"unlocked\":false,\"headline\":\"INVALID FINGERPRINT\",\"message\":\"Invalid Fingerprint\"}");
      delay(1500);
    }
  } else if (p == FINGERPRINT_NOTFOUND) {
    store.invalidEvents++;
    saveStore();
    setLockState(false);
    Serial.println("RESULT: Invalid Fingerprint (not registered)");
    updateOled("Invalid Finger", "Access Denied");
    emitJson("{\"type\":\"scan_result\",\"result\":\"INVALID\",\"finger_id\":-1,\"unlocked\":false,\"headline\":\"INVALID FINGERPRINT\",\"message\":\"Invalid Fingerprint\"}");
    delay(1500);
  } else {
    probeSensor(false);
  }

  waitForFingerRemoval();
  updateOled("Sensor Ready", "Place finger now");
}

void setup() {
  setLockState(false);
  WiFi.mode(WIFI_OFF); // Emergency offline mode: radio disabled completely
  Serial.begin(115200);
  delay(400);

  Serial.println("\nBOOT_OK (OFFLINE USB MODE - NO WIFI / NO SERVER)");
  loadStore();

  oledReady = oled.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  updateOled("DuoGuard Offline", "Checking AS608...");

  Serial.println("SENSOR_INITIALIZING (RX=D6, TX=D5, 57600 baud)");
  fingerStream.begin(FP_BAUD_RATE);
  digitalWrite(FP_TX_PIN, HIGH);
  delay(120);
  fingerStream.flush();

  for (int i = 0; i < 3; i++) {
    if (finger.verifyPassword()) {
      sensorReady = true;
      break;
    }
    delay(120);
  }

  if (sensorReady) {
    Serial.println("SENSOR_CONNECTED");
    refreshOccupiedSlots();
    updateOled("Sensor Ready", "Place finger now");
    Serial.println("WAITING_FOR_FINGER");
  } else {
    Serial.println("SENSOR_ERROR: AS608 did not respond (check 3.3V, GND, D6 RX, D5 TX)");
    updateOled("Sensor Offline", "Check D6/D5/3V3");
  }
  emitFullStatus();
}

void loop() {
  checkSerialCommands();

  unsigned long now = millis();
  if (now - lastSensorHealthMs >= 3000UL) {
    lastSensorHealthMs = now;
    probeSensor(true);
  }

  if (sensorReady) {
    scanLiveFinger();
  }
  delay(60);
  yield();
}
