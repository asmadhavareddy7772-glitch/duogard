/*
 * DuoGuard - Stage 4: Dual-Fingerprint Identification Firmware
 * File: DuoGuard_Stage4_Identification.ino
 * Board: NodeMCU 1.0 (ESP-12E Module)
 *
 * Verified Physical Hardware Wiring:
 *   NodeMCU D6 (GPIO12) = SoftwareSerial RX <-- AS608 TX
 *   NodeMCU D5 (GPIO14) = SoftwareSerial TX --> AS608 RX
 *   Sensor Power        = 3.3V / GND
 *   UART Baud Rate      = 57600
 *
 * Assigned DuoGuard Unused IDs (Verified Empty Before Enrollment):
 *   ID #4 = NORMAL Authentication
 *   ID #5 = DURESS (Silent Alert Simulation)
 *
 * Security Rules:
 *   - Never prints or transmits raw fingerprint images or templates.
 *   - Prevents duress fingerprint from receiving normal access.
 *   - Simulates duress alert locally on Serial Monitor only (no server/alert yet).
 */

#include <Arduino.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#define FP_RX_PIN D6
#define FP_TX_PIN D5
#define FP_BAUD_RATE 57600

#define NORMAL_FINGER_ID 4
#define DURESS_FINGER_ID 5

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
      if (_ss.available() && _ss.peek() == 0x01) { return 0xEF; }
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

SoftwareSerial rawFingerSerial(FP_RX_PIN, FP_TX_PIN);
DuoGuardFingerStream fingerStream(rawFingerSerial);
Adafruit_Fingerprint finger = Adafruit_Fingerprint(&fingerStream);

void waitForFingerRemoval() {
  delay(800);
  while (finger.getImage() != FINGERPRINT_NOFINGER) {
    delay(100);
    yield();
  }
  Serial.println("Ready for next scan...\n");
}

void scanAndClassify() {
  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) {
    return;
  }
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("[COMM ERROR] Sensor communication failure during image capture.");
    delay(500);
    return;
  }
  if (p != FINGERPRINT_OK) {
    Serial.print("[SENSOR ERROR] Could not capture image (code 0x");
    Serial.print(p, HEX);
    Serial.println(").");
    delay(300);
    return;
  }

  p = finger.image2Tz(1);
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("[COMM ERROR] Sensor communication failure during template conversion.");
    waitForFingerRemoval();
    return;
  }
  if (p != FINGERPRINT_OK) {
    Serial.println("Fingerprint image unclear. Please scan again.");
    waitForFingerRemoval();
    return;
  }

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    uint16_t matchedId = finger.fingerID;
    Serial.print("Matched ID: #");
    Serial.print(matchedId);
    Serial.print(" (confidence: ");
    Serial.print(finger.confidence);
    Serial.println(")");

    if (matchedId == NORMAL_FINGER_ID) {
      Serial.println("Fingerprint matched.");
      Serial.println("Authentication type: NORMAL.");
      Serial.println("Access decision: ALLOW.");
    } else if (matchedId == DURESS_FINGER_ID) {
      Serial.println("Fingerprint matched.");
      Serial.println("Authentication type: DURESS.");
      Serial.println("Access decision: DENY NORMAL ACCESS.");
      Serial.println("Alert status: Duress detected.");
    } else {
      Serial.println("Fingerprint not recognized for DuoGuard.");
      Serial.println("Authentication type: UNKNOWN.");
      Serial.println("Access decision: DENY.");
    }
  } else if (p == FINGERPRINT_NOTFOUND) {
    Serial.println("Fingerprint not recognized.");
    Serial.println("Authentication type: UNKNOWN.");
    Serial.println("Access decision: DENY.");
  } else if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("[COMM ERROR] Sensor communication failure during search.");
  } else {
    Serial.print("[SENSOR ERROR] Search failed (code 0x");
    Serial.print(p, HEX);
    Serial.println(").");
  }

  waitForFingerRemoval();
}

void setup() {
  Serial.begin(115200);
  delay(600);

  Serial.println();
  Serial.println("====================================================");
  Serial.println("  DuoGuard - Stage 4: Fingerprint Identification    ");
  Serial.println("====================================================");
  Serial.print("Normal ID: #"); Serial.print(NORMAL_FINGER_ID);
  Serial.print(" | Duress ID: #"); Serial.println(DURESS_FINGER_ID);

  fingerStream.begin(FP_BAUD_RATE);
  digitalWrite(FP_TX_PIN, HIGH);
  delay(120);
  fingerStream.flush();

  bool verified = false;
  for (int attempt = 1; attempt <= 3; attempt++) {
    if (finger.verifyPassword()) {
      verified = true;
      break;
    }
    fingerStream.flush();
    delay(100);
  }

  if (!verified) {
    Serial.println("[COMM ERROR] Fingerprint sensor not detected! Check D6/D5 wiring & 3.3V.");
    while (true) { delay(1000); }
  }

  finger.getTemplateCount();
  Serial.print("[OK] Sensor ready. Stored templates: ");
  Serial.println(finger.templateCount);
  Serial.println("Place a finger on the sensor to test identification...\n");
}

void loop() {
  scanAndClassify();
  delay(60);
  yield();
}

