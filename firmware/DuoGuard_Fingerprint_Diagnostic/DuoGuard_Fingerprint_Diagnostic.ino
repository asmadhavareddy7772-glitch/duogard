/*
 * DuoGuard_Fingerprint_Diagnostic.ino (Task A Standalone Hardware Diagnostic)
 * Verifies ESP8266 boot, AS608 UART comms (D6 RX / D5 TX @ 57600, 3.3V),
 * live finger detection, image capture, template conversion, and ID matching.
 * Read-only: never overwrites or deletes existing enrolled fingerprints.
 */

#include <Arduino.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#define FP_RX_PIN D6
#define FP_TX_PIN D5
#define FP_BAUD   57600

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

SoftwareSerial rawSerial(FP_RX_PIN, FP_TX_PIN);
DuoGuardFingerStream fingerStream(rawSerial);
Adafruit_Fingerprint finger = Adafruit_Fingerprint(&fingerStream);
bool sensorOk = false;

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("BOOT_OK");
  Serial.println("SENSOR_INITIALIZING");

  fingerStream.begin(FP_BAUD);
  digitalWrite(FP_TX_PIN, HIGH);
  delay(120);
  fingerStream.flush();

  for (int i = 0; i < 3; i++) {
    if (finger.verifyPassword()) { sensorOk = true; break; }
    delay(120);
  }

  if (!sensorOk) {
    Serial.println("SENSOR_ERROR: No valid response from AS608 (check 3.3V, GND, D6/D5 wiring, 57600 baud)");
    return;
  }

  Serial.println("SENSOR_CONNECTED");
  if (finger.getParameters() == FINGERPRINT_OK) {
    Serial.print("SENSOR_CAPACITY: ");
    Serial.println(finger.capacity);
  }
  if (finger.getTemplateCount() == FINGERPRINT_OK) {
    Serial.print("SENSOR_TEMPLATES: ");
    Serial.println(finger.templateCount);
  }
  Serial.println("WAITING_FOR_FINGER");
}

void loop() {
  if (!sensorOk) {
    delay(3000);
    if (finger.verifyPassword()) {
      sensorOk = true;
      Serial.println("SENSOR_CONNECTED");
      Serial.println("WAITING_FOR_FINGER");
    }
    return;
  }

  uint8_t p = finger.getImage();
  if (p == FINGERPRINT_NOFINGER) {
    delay(80);
    return;
  }
  if (p == FINGERPRINT_PACKETRECIEVEERR) {
    Serial.println("SENSOR_COMM_ERROR: Packet receive error during getImage()");
    delay(500);
    return;
  }
  if (p != FINGERPRINT_OK) return;

  Serial.println("FINGER_DETECTED");
  if (finger.image2Tz(1) != FINGERPRINT_OK) {
    Serial.println("SENSOR_IMAGE_ERROR: Could not extract template (press flatter)");
    delay(800);
    return;
  }

  p = finger.fingerSearch();
  if (p == FINGERPRINT_OK) {
    Serial.println("FINGERPRINT_MATCHED");
    Serial.print("FINGERPRINT_ID: ");
    Serial.println(finger.fingerID);
  } else if (p == FINGERPRINT_NOTFOUND) {
    Serial.println("FINGERPRINT_UNKNOWN (not registered)");
  } else {
    Serial.print("SENSOR_SEARCH_ERROR: code=0x");
    Serial.println(p, HEX);
  }

  while (finger.getImage() != FINGERPRINT_NOFINGER) {
    delay(80);
    yield();
  }
  Serial.println("WAITING_FOR_FINGER");
}
