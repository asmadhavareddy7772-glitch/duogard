/*
 * DuoGuard_Simple_Offline.ino
 * Pure USB-Serial Fingerprint Monitor & Enrollment Prototype (NO Wi-Fi, NO Server)
 *
 * Hardware (Verified Wiring):
 *   NodeMCU D6 (GPIO12) = SoftwareSerial RX <-- AS608 TX
 *   NodeMCU D5 (GPIO14) = SoftwareSerial TX --> AS608 RX @ 57600 baud
 *   AS608 VCC = 3.3V, GND = GND
 *   OLED SDA = D2 (GPIO4), SCL = D1 (GPIO5) @ 0x3C
 *
 * USB Serial Protocol (115200 baud, one clean JSON object per line):
 *   Incoming commands:
 *     STATUS
 *     ENROLL:<slot>   (0 = auto-select first available slot; never overwrites occupied slots)
 *   Outgoing events:
 *     {"event":"SENSOR_CONNECTED","capacity":300,"occupied":[...],"status":"success"}
 *     {"event":"SENSOR_DISCONNECTED","status":"error","message":"..."}
 *     {"event":"FINGER_DETECTED","status":"success"}
 *     {"event":"FINGER_MATCHED","finger_id":1,"confidence":190,"status":"success"}
 *     {"event":"UNKNOWN_FINGER","status":"denied"}
 *     {"event":"ENROLL_PROGRESS","finger_id":1,"step":"WAIT_SCAN_1","message":"...","status":"info"}
 *     {"event":"ENROLL_SUCCESS","finger_id":1,"status":"success"}
 *     {"event":"ENROLL_FAILED","finger_id":1,"message":"...","status":"error"}
 */

#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#include "DuoGuardOled.h"

#define FP_RX_PIN    D6
#define FP_TX_PIN    D5
#define FP_BAUD_RATE 57600
#define OLED_SDA_PIN D2
#define OLED_SCL_PIN D1

// Compensates for esp8266 2.0.0 SoftwareSerial wakeup latency (0xEF -> 0xF7 before 0x01)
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

bool sensorReady = false;
uint16_t sensorCapacity = 300;
bool occupiedSlots[301];
unsigned long lastHealthCheckMs = 0;
String rxLine = "";

void showOled(const char *l1, const char *l2 = "") {
  if (oledReady) oled.showStatus("DUOGUARD MONITOR", l1, l2);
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
    sendJson("{\"event\":\"SENSOR_DISCONNECTED\",\"status\":\"error\",\"message\":\"AS608 did not respond on D6/D5 @ 57600\"}");
    return;
  }
  String occ = "[";
  bool first = true;
  for (uint16_t id = 1; id <= sensorCapacity && id <= 300; id++) {
    if (occupiedSlots[id]) {
      if (!first) occ += ",";
      occ += String(id);
      first = false;
    }
  }
  occ += "]";
  sendJson(String("{\"event\":\"SENSOR_CONNECTED\",\"capacity\":") + String(sensorCapacity) +
           ",\"occupied\":" + occ + ",\"status\":\"success\"}");
}

bool probeSensor(bool emitOnChange) {
  bool prev = sensorReady;
  if (finger.verifyPassword()) {
    sensorReady = true;
    if (!prev && emitOnChange) {
      refreshSensorInventory();
      emitSensorStatus();
      showOled("Sensor Ready", "Place finger now");
    }
    return true;
  }
  sensorReady = false;
  if (prev && emitOnChange) {
    emitSensorStatus();
    showOled("Sensor Offline", "Check D6/D5/3.3V");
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

bool captureStep(uint8_t bufSlot, const char *stepCode, const char *oledText, uint16_t fid) {
  showOled(oledText, "Hold finger steady");
  unsigned long start = millis();
  while (millis() - start < 30000UL) {
    uint8_t p = finger.getImage();
    if (p == FINGERPRINT_PACKETRECIEVEERR) {
      probeSensor(true);
      return false;
    }
    if (p == FINGERPRINT_OK) {
      sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(fid) +
               ",\"step\":\"" + String(stepCode) + "\",\"message\":\"Image captured\",\"status\":\"info\"}");
      if (finger.image2Tz(bufSlot) == FINGERPRINT_OK) return true;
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
    if (!occupiedSlots[id]) return id;
  }
  return 0;
}

void handleEnrollment(uint16_t requestedId) {
  if (!probeSensor(false)) {
    sendJson("{\"event\":\"ENROLL_FAILED\",\"finger_id\":0,\"message\":\"Sensor disconnected\",\"status\":\"error\"}");
    emitSensorStatus();
    return;
  }

  refreshSensorInventory();
  uint16_t targetId = (requestedId == 0) ? firstFreeSlot() : requestedId;
  if (targetId < 1 || targetId > sensorCapacity || targetId > 300) {
    sendJson("{\"event\":\"ENROLL_FAILED\",\"finger_id\":0,\"message\":\"No available slot on sensor\",\"status\":\"error\"}");
    return;
  }

  if (occupiedSlots[targetId] || finger.loadModel(targetId) == FINGERPRINT_OK) {
    occupiedSlots[targetId] = true;
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"message\":\"Slot is already occupied; overwrite blocked\",\"status\":\"error\"}");
    return;
  }

  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"step\":\"WAIT_SCAN_1\",\"message\":\"Scan 1/2: Place your finger on the sensor\",\"status\":\"info\"}");
  if (!captureStep(1, "SCAN_1_CAPTURED", "Enroll Scan 1/2", targetId)) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"message\":\"Scan 1/2 timed out or communication failed\",\"status\":\"error\"}");
    showOled("Sensor Ready", "Place finger now");
    return;
  }

  showOled("Lift Finger", "Wait for Scan 2");
  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"step\":\"LIFT_FINGER\",\"message\":\"Scan 1/2 done! Lift finger, then place the same finger again\",\"status\":\"info\"}");
  waitForFingerRemoval();
  delay(500);

  sendJson(String("{\"event\":\"ENROLL_PROGRESS\",\"finger_id\":") + String(targetId) +
           ",\"step\":\"WAIT_SCAN_2\",\"message\":\"Scan 2/2: Place the same finger again\",\"status\":\"info\"}");
  if (!captureStep(2, "SCAN_2_CAPTURED", "Enroll Scan 2/2", targetId)) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"message\":\"Scan 2/2 timed out\",\"status\":\"error\"}");
    showOled("Sensor Ready", "Place finger now");
    return;
  }

  if (finger.createModel() != FINGERPRINT_OK) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"message\":\"Two scans did not match\",\"status\":\"error\"}");
    waitForFingerRemoval();
    showOled("Sensor Ready", "Place finger now");
    return;
  }

  if (finger.storeModel(targetId) != FINGERPRINT_OK || finger.loadModel(targetId) != FINGERPRINT_OK) {
    sendJson(String("{\"event\":\"ENROLL_FAILED\",\"finger_id\":") + String(targetId) +
             ",\"message\":\"Sensor failed to store or verify template\",\"status\":\"error\"}");
    waitForFingerRemoval();
    showOled("Sensor Ready", "Place finger now");
    return;
  }

  occupiedSlots[targetId] = true;
  waitForFingerRemoval();
  showOled("Enrolled OK!", (String("Slot #") + String(targetId)).c_str());
  sendJson(String("{\"event\":\"ENROLL_SUCCESS\",\"finger_id\":") + String(targetId) + ",\"status\":\"success\"}");
  emitSensorStatus();
  delay(1000);
  showOled("Sensor Ready", "Place finger now");
}

void handleSerialCommand(String cmd) {
  cmd.trim();
  if (cmd.length() == 0) return;

  if (cmd.equalsIgnoreCase("STATUS") || cmd.equalsIgnoreCase("PING")) {
    probeSensor(false);
    if (sensorReady) refreshSensorInventory();
    emitSensorStatus();
  } else if (cmd.startsWith("ENROLL")) {
    int colon = cmd.indexOf(':');
    uint16_t fid = (colon > 0) ? (uint16_t)cmd.substring(colon + 1).toInt() : 0;
    handleEnrollment(fid);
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
    } else if (rxLine.length() < 64) {
      rxLine += c;
    }
  }
}

void scanFingerprint() {
  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) return;
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    probeSensor(true);
    return;
  }
  if (p != FINGERPRINT_OK) return;

  sendJson("{\"event\":\"FINGER_DETECTED\",\"status\":\"success\"}");
  showOled("Finger Detected", "Scanning...");

  if (finger.image2Tz(1) != FINGERPRINT_OK) {
    sendJson("{\"event\":\"SCAN_UNCLEAR\",\"status\":\"error\",\"message\":\"Unclear print; place finger flat\"}");
    showOled("Scan Unclear", "Try again");
    waitForFingerRemoval();
    delay(400);
    showOled("Sensor Ready", "Place finger now");
    return;
  }

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    char idLine[24];
    snprintf(idLine, sizeof(idLine), "ID #%u", finger.fingerID);
    showOled("Finger Matched", idLine);
    sendJson(String("{\"event\":\"FINGER_MATCHED\",\"finger_id\":") + String(finger.fingerID) +
             ",\"confidence\":" + String(finger.confidence) + ",\"status\":\"success\"}");
  } else if (p == FINGERPRINT_NOTFOUND) {
    showOled("Unknown Finger", "Not registered");
    sendJson("{\"event\":\"UNKNOWN_FINGER\",\"status\":\"denied\"}");
  } else {
    probeSensor(true);
  }

  waitForFingerRemoval();
  delay(300);
  showOled("Sensor Ready", "Place finger now");
}

void setup() {
  WiFi.mode(WIFI_OFF); // Completely disable Wi-Fi for pure USB operation
  Serial.begin(115200);
  delay(400);

  oledReady = oled.begin(OLED_SDA_PIN, OLED_SCL_PIN);
  showOled("DuoGuard USB", "Checking sensor");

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
  if (now - lastHealthCheckMs >= 3000UL) {
    lastHealthCheckMs = now;
    probeSensor(true);
  }

  if (sensorReady) {
    scanFingerprint();
  }
  delay(60);
  yield();
}
