/*
 * DuoGuard_Simple_Offline.ino
 * Standalone Offline USB-Serial Fingerprint Firmware (NO Wi-Fi, NO Server, NO Internet)
 *
 * Verified Physical Hardware Wiring:
 *   NodeMCU D6 (GPIO12) = SoftwareSerial RX <-- AS608 TX
 *   NodeMCU D5 (GPIO14) = SoftwareSerial TX --> AS608 RX @ 57600 baud
 *   AS608 VCC           = 3.3V, GND = GND
 *   OLED SDA            = D2 (GPIO4), SCL = D1 (GPIO5) @ 0x3C
 *   USB Serial          = 115200 baud (100% pure JSON-lines, zero mixed debug text)
 *
 * Commands (115200 baud, newline terminated):
 *   STATUS | PING
 *   ENROLL:<slot>                   (0 = auto-select first unused slot; role = NORMAL)
 *   ENROLL_NORMAL:<slot>            (0 = auto-select first unused slot; role = NORMAL)
 *   ENROLL_SECRET:<slot>            (0 = auto-select first unused slot; role = SECRET)
 *   SET_ROLE:<slot>:<NORMAL|SECRET|NONE>
 */

#include <Arduino.h>
#include <EEPROM.h>
#include <ESP8266WiFi.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#include "DuoGuardOled.h"

#define FP_RX_PIN              D6
#define FP_TX_PIN              D5
#define FP_BAUD_RATE           57600
#define OLED_SDA_PIN           D2
#define OLED_SCL_PIN           D1
#define ENABLE_TEST_EVENT_CMD  0

static const uint8_t ROLE_NONE   = 0;
static const uint8_t ROLE_NORMAL = 1;
static const uint8_t ROLE_SECRET = 2;

struct OfflineRoleStore {
  uint32_t magic;
  uint16_t version;
  uint8_t roles[301];
  uint32_t normalCount;
  uint32_t secretCount;
  uint32_t invalidCount;
  uint32_t checksum;
};

// Compensates for esp8266 2.0.0 SoftwareSerial ISR wakeup latency (0xEF -> 0xF7 before 0x01)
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

OfflineRoleStore store;
bool sensorReady = false;
uint8_t commErrStreak = 0;
uint16_t sensorCapacity = 300;
bool occupiedSlots[301];
unsigned long lastHealthCheckMs = 0;
String rxLine = "";

uint32_t calcChecksum(const OfflineRoleStore &s) {
  const uint8_t *p = (const uint8_t *)&s;
  size_t len = sizeof(OfflineRoleStore) - sizeof(uint32_t);
  uint32_t h = 2166136261UL;
  for (size_t i = 0; i < len; i++) {
    h ^= p[i];
    h *= 16777619UL;
  }
  return h;
}

void saveStore() {
  store.magic = 0x444F4632UL;
  store.version = 2;
  store.checksum = calcChecksum(store);
  EEPROM.put(0, store);
  EEPROM.commit();
}

void loadStore() {
  EEPROM.begin(1024);
  EEPROM.get(0, store);
  if (store.magic != 0x444F4632UL || store.version != 2 || store.checksum != calcChecksum(store)) {
    memset(&store, 0, sizeof(store));
    saveStore();
  }
}

void showOled(const char *l1, const char *l2 = "") {
  if (oledReady) oled.showStatus("DUOGUARD USB", l1, l2);
}

void sendJson(const String &json) {
  Serial.println(json);
}

void refreshSensorInventory() {
  memset(occupiedSlots, 0, sizeof(occupiedSlots));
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
  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (expected != 65535 && found >= expected) break;
    if (finger.loadModel(id) == FINGERPRINT_OK) {
      occupiedSlots[id] = true;
      found++;
    }
    yield();
  }
}

void emitSensorStatus() {
  if (!sensorReady) {
    sendJson("{\"event\":\"SENSOR_ERROR\",\"status\":\"error\",\"message\":\"AS608 did not respond on D6/D5 @ 57600\"}");
    return;
  }

  String occ = "[";
  String norm = "[";
  String sec = "[";
  bool fOcc = true, fNorm = true, fSec = true;

  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (occupiedSlots[id]) {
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

  sendJson(String("{\"event\":\"SENSOR_CONNECTED\",\"capacity\":") + String(sensorCapacity) +
           ",\"occupied\":" + occ +
           ",\"normal_slots\":" + norm +
           ",\"secret_slots\":" + sec +
           ",\"counts\":{\"normal\":" + String(store.normalCount) +
           ",\"secret\":" + String(store.secretCount) +
           ",\"invalid\":" + String(store.invalidCount) +
           "},\"status\":\"success\"}");
  sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
}

bool probeSensor(bool emitOnChange) {
  bool prev = sensorReady;
  if (finger.verifyPassword()) {
    sensorReady = true;
    commErrStreak = 0;
    if (!prev && emitOnChange) {
      refreshSensorInventory();
      showOled("Sensor Ready", "Place finger now");
      emitSensorStatus();
    }
    return true;
  }
  sensorReady = false;
  if (prev && emitOnChange) {
    showOled("Sensor Offline", "Check D6/D5/3.3V");
    emitSensorStatus();
  }
  return false;
}

void waitForFingerRemoval() {
  unsigned long start = millis();
  while (millis() - start < 4000UL) {
    if (finger.getImage() == FINGERPRINT_NOFINGER) break;
    delay(80);
    yield();
  }
}

bool captureStep(uint8_t bufSlot, const char *stepCode, const char *oledText, uint16_t fid, const char *roleLabel) {
  showOled(oledText, "Hold finger steady");
  unsigned long start = millis();
  uint8_t errStreak = 0;
  while (millis() - start < 30000UL) {
    uint8_t p = finger.getImage();
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      if (++errStreak < 4) {
        delay(40);
        continue;
      }
      probeSensor(true);
      return false;
    }
    errStreak = 0;
    if (p == FINGERPRINT_OK) {
      sendJson("{\"event\":\"CAPTURING\",\"status\":\"info\"}");
      sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(fid) +
               ",\"role\":\"" + roleLabel + "\",\"step\":\"" + String(stepCode) +
               "\",\"message\":\"Capturing fingerprint image...\",\"status\":\"info\"}");
      if (finger.image2Tz(bufSlot) == FINGERPRINT_OK) {
        sendJson("{\"event\":\"CAPTURE_SUCCESS\",\"status\":\"success\"}");
        return true;
      }
      sendJson("{\"event\":\"CAPTURE_FAILED\",\"status\":\"error\",\"message\":\"Unclear print; place finger flat\"}");
      showOled("Image Unclear", "Try again...");
      waitForFingerRemoval();
      delay(400);
      showOled(oledText, "Hold finger steady");
    }
    delay(80);
    yield();
  }
  return false;
}

uint16_t firstFreeSlot() {
  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (!occupiedSlots[id] && store.roles[id] == ROLE_NONE) return id;
  }
  return 0;
}

void handleEnrollment(uint8_t role, uint16_t requestedId) {
  const char *roleLabel = (role == ROLE_SECRET) ? "SECRET" : "NORMAL";

  if (!probeSensor(false)) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":0,\"role\":\"") + roleLabel +
             "\",\"message\":\"Sensor disconnected\",\"status\":\"error\"}");
    emitSensorStatus();
    return;
  }

  refreshSensorInventory();
  uint16_t targetId = (requestedId == 0) ? firstFreeSlot() : requestedId;
  if (targetId < 1 || targetId > sensorCapacity || targetId > 300) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":0,\"role\":\"") + roleLabel +
             "\",\"message\":\"No available slot on sensor\",\"status\":\"error\"}");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  if (occupiedSlots[targetId] || finger.loadModel(targetId) == FINGERPRINT_OK) {
    occupiedSlots[targetId] = true;
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel +
             "\",\"message\":\"Slot is already occupied; overwrite blocked\",\"status\":\"error\"}");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  sendJson(String("{\"event\":\"ENROLL_ACK\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"status\":\"info\"}");

  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel +
           "\",\"step\":\"ENROLLMENT_STEP_1\",\"message\":\"Scan 1/2: Place your finger firmly on the sensor\",\"status\":\"info\"}");

  if (!captureStep(1, "ENROLLMENT_STEP_1", "Enroll Scan 1/2", targetId, roleLabel)) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel +
             "\",\"message\":\"Scan 1/2 timed out or sensor failed\",\"status\":\"error\"}");
    showOled("Sensor Ready", "Place finger now");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  showOled("Lift Finger", "Wait for Scan 2");
  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel +
           "\",\"step\":\"WAITING_FOR_SECOND_SCAN\",\"message\":\"Scan 1/2 captured! Lift finger, then place the same finger again\",\"status\":\"info\"}");
  waitForFingerRemoval();
  delay(500);

  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel +
           "\",\"step\":\"ENROLLMENT_STEP_2\",\"message\":\"Scan 2/2: Place the same finger again\",\"status\":\"info\"}");
  if (!captureStep(2, "ENROLLMENT_STEP_2", "Enroll Scan 2/2", targetId, roleLabel)) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel +
             "\",\"message\":\"Scan 2/2 timed out\",\"status\":\"error\"}");
    showOled("Sensor Ready", "Place finger now");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  if (finger.createModel() != FINGERPRINT_OK) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel +
             "\",\"message\":\"Two scans did not match. Try again.\",\"status\":\"error\"}");
    waitForFingerRemoval();
    showOled("Sensor Ready", "Place finger now");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  if (finger.storeModel(targetId) != FINGERPRINT_OK || finger.loadModel(targetId) != FINGERPRINT_OK) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"role\":\"" + roleLabel +
             "\",\"message\":\"Sensor failed storing or verifying template\",\"status\":\"error\"}");
    waitForFingerRemoval();
    showOled("Sensor Ready", "Place finger now");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  occupiedSlots[targetId] = true;
  store.roles[targetId] = role;
  saveStore();
  waitForFingerRemoval();

  showOled("Enrolled OK!", (String("Slot #") + String(targetId)).c_str());
  sendJson(String("{\"event\":\"ENROLL_SUCCESS\",\"finger_id\":") + String(targetId) +
           ",\"role\":\"" + roleLabel + "\",\"status\":\"success\"}");
  emitSensorStatus();
  delay(900);
  showOled("Sensor Ready", "Place finger now");
}

void handleSerialCommand(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;

  if (cmd.equalsIgnoreCase("STATUS") || cmd.equalsIgnoreCase("PING")) {
    sendJson("{\"event\":\"SENSOR_INITIALIZING\",\"status\":\"info\"}");
    probeSensor(false);
    if (sensorReady) refreshSensorInventory();
    emitSensorStatus();
#if ENABLE_TEST_EVENT_CMD
  } else if (cmd.equalsIgnoreCase("TEST_EVENT")) {
    sendJson("{\"event\":\"TEST_EVENT\",\"message\":\"USB serial diagnostic OK\",\"status\":\"success\"}");
#endif
  } else if (cmd.startsWith("ENROLL_SECRET")) {
    int colon = cmd.indexOf(':');
    uint16_t fid = (colon > 0) ? (uint16_t)cmd.substring(colon + 1).toInt() : 0;
    handleEnrollment(ROLE_SECRET, fid);
  } else if (cmd.startsWith("ENROLL_NORMAL") || cmd.startsWith("ENROLL")) {
    int colon = cmd.indexOf(':');
    uint16_t fid = (colon > 0) ? (uint16_t)cmd.substring(colon + 1).toInt() : 0;
    handleEnrollment(ROLE_NORMAL, fid);
  } else if (cmd.startsWith("SET_ROLE:")) {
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
        emitSensorStatus();
      }
    }
  }
}

void readSerialCommands() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (rxLine.length() > 0) {
        handleSerialCommand(rxLine);
        rxLine = "";
      }
    } else if (rxLine.length() < 96) {
      rxLine += c;
    }
  }
}

void scanFingerprint() {
  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) {
    commErrStreak = 0;
    return;
  }
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    if (++commErrStreak < 3) {
      delay(40);
      return;
    }
    probeSensor(true);
    return;
  }
  if (p != FINGERPRINT_OK) return;
  commErrStreak = 0;

  showOled("Finger Detected", "Capturing...");
  sendJson("{\"event\":\"FINGER_DETECTED\",\"status\":\"success\"}");
  sendJson("{\"event\":\"CAPTURING\",\"status\":\"info\"}");

  if (finger.image2Tz(1) != FINGERPRINT_OK) {
    showOled("Scan Unclear", "Try again");
    sendJson("{\"event\":\"CAPTURE_FAILED\",\"status\":\"error\",\"message\":\"Unclear print; place finger flat\"}");
    waitForFingerRemoval();
    delay(400);
    showOled("Sensor Ready", "Place finger now");
    sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
    return;
  }

  sendJson("{\"event\":\"CAPTURE_SUCCESS\",\"status\":\"success\"}");
  showOled("Verifying...", "Matching print");
  sendJson("{\"event\":\"VERIFYING\",\"status\":\"info\"}");

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    uint16_t fid = finger.fingerID;
    uint8_t role = (fid <= 300) ? store.roles[fid] : ROLE_NONE;
    const char *roleStr = "UNASSIGNED";
    bool unlocked = false;

    if (role == ROLE_NORMAL) {
      roleStr = "NORMAL";
      unlocked = true;
      store.normalCount++;
      saveStore();
      char idLine[24];
      snprintf(idLine, sizeof(idLine), "Slot #%u", fid);
      showOled("ACCESS GRANTED", idLine);
    } else if (role == ROLE_SECRET) {
      roleStr = "SECRET";
      unlocked = false;
      store.secretCount++;
      saveStore();
      showOled("Scan Complete", "Please try again");
    } else {
      char idLine[24];
      snprintf(idLine, sizeof(idLine), "ID #%u", fid);
      showOled("Finger Matched", idLine);
    }

    sendJson(String("{\"event\":\"FINGER_MATCHED\",\"finger_id\":") + String(fid) +
             ",\"confidence\":" + String(finger.confidence) +
             ",\"role\":\"" + roleStr +
             "\",\"unlocked\":" + (unlocked ? "true" : "false") +
             ",\"status\":\"success\"}");
  } else if (p == FINGERPRINT_NOTFOUND) {
    store.invalidCount++;
    saveStore();
    showOled("Unknown Finger", "Not registered");
    sendJson("{\"event\":\"UNKNOWN_FINGER\",\"status\":\"denied\",\"message\":\"Invalid Fingerprint\"}");
  } else {
    probeSensor(true);
  }

  waitForFingerRemoval();
  delay(350);
  showOled("Sensor Ready", "Place finger now");
  sendJson("{\"event\":\"WAITING_FOR_FINGER\",\"status\":\"info\"}");
}

void setup() {
  WiFi.mode(WIFI_OFF); // Completely disable Wi-Fi for pure USB operation
  Serial.begin(115200);
  delay(400);
  loadStore();

  oledReady = oled.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  showOled("DuoGuard USB", "Checking sensor");
  sendJson("{\"event\":\"SENSOR_INITIALIZING\",\"status\":\"info\"}");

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
    refreshSensorInventory();
    showOled("Sensor Ready", "Place finger now");
  } else {
    showOled("Sensor Offline", "Check D6/D5/3.3V");
  }
  emitSensorStatus();
}

void loop() {
  readSerialCommands();

  unsigned long now = millis();
  if (now - lastHealthCheckMs >= 4000UL) {
    lastHealthCheckMs = now;
    probeSensor(true);
  }

  if (sensorReady) {
    scanFingerprint();
  }
  delay(60);
  yield();
}
