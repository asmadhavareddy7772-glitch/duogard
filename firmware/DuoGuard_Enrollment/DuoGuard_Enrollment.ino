/*
 * DuoGuard - Stage 4: Safe Dual-Fingerprint Enrollment Firmware
 * File: DuoGuard_Stage4_Enrollment.ino
 * Board: NodeMCU 1.0 (ESP-12E Module)
 *
 * Verified Physical Hardware Wiring:
 *   NodeMCU D6 (GPIO12) = SoftwareSerial RX <-- AS608 TX
 *   NodeMCU D5 (GPIO14) = SoftwareSerial TX --> AS608 RX
 *   Sensor Power        = 3.3V / GND
 *   UART Baud Rate      = 57600
 *
 * Safety Rules Enforced:
 *   - Never overwrites IDs #1 or #2 or any already-occupied slot.
 *   - Never deletes or resets existing templates.
 *   - Never reads or exposes raw fingerprint images or templates.
 */

#include <Arduino.h>
#include <SoftwareSerial.h>
#include <Adafruit_Fingerprint.h>

#define FP_RX_PIN D6
#define FP_TX_PIN D5
#define FP_BAUD_RATE 57600

#define SUGGESTED_NORMAL_ID 4
#define SUGGESTED_DURESS_ID 5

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

uint16_t enrolledNormalId = 0;
uint16_t enrolledDuressId = 0;

String readSerialLine() {
  String line = "";
  while (true) {
    while (Serial.available()) {
      char c = Serial.read();
      if (c == '\r') continue;
      if (c == '\n') {
        line.trim();
        if (line.length() > 0) return line;
      } else {
        line += c;
      }
    }
    delay(20);
    yield();
  }
}

bool isSlotProtectedOrOccupied(uint16_t id) {
  if (id == 1 || id == 2) {
    Serial.print("[BLOCKED] ID #");
    Serial.print(id);
    Serial.println(" is protected (Stage 4 rule: never overwrite ID #1 or #2).");
    return true;
  }
  uint8_t res = finger.loadModel(id);
  if (res == FINGERPRINT_OK) {
    Serial.print("[BLOCKED] ID #");
    Serial.print(id);
    Serial.println(" already contains an existing fingerprint template!");
    return true;
  }
  return false;
}

uint16_t promptUnusedId(const char* roleLabel, uint16_t suggestedId, uint16_t excludeId) {
  while (true) {
    Serial.println();
    Serial.print("Enter selected unused ID for ");
    Serial.print(roleLabel);
    Serial.print(" (recommended ID: ");
    Serial.print(suggestedId);
    Serial.println("):");

    String input = readSerialLine();
    int id = input.toInt();
    if (id < 1 || id > (int)finger.capacity) {
      Serial.print("[ERROR] ID must be between 1 and ");
      Serial.println(finger.capacity);
      continue;
    }
    if ((uint16_t)id == excludeId) {
      Serial.println("[ERROR] Duress ID must be different from Normal ID.");
      continue;
    }
    if (isSlotProtectedOrOccupied((uint16_t)id)) {
      Serial.println("Please choose an empty, unprotected ID.");
      continue;
    }
    Serial.print("[OK] ID #");
    Serial.print(id);
    Serial.println(" verified empty and safe for enrollment.");
    return (uint16_t)id;
  }
}

bool captureToBuffer(uint8_t slot, const char* promptText) {
  Serial.println(promptText);
  int p = -1;
  while (p != FINGERPRINT_OK) {
    p = finger.getImage();
    switch (p) {
      case FINGERPRINT_OK:
        Serial.println("\n[OK] Fingerprint image captured.");
        break;
      case FINGERPRINT_NOFINGER:
        Serial.print(".");
        delay(100);
        break;
      case FINGERPRINT_PACKETRECIEVEERR:
        Serial.println("\n[ERROR] UART communication error while capturing.");
        return false;
      case FINGERPRINT_IMAGEFAIL:
        Serial.println("\n[ERROR] Imaging failed. Clean sensor window and try again.");
        return false;
      default:
        Serial.print("\n[ERROR] Capture error code 0x");
        Serial.println(p, HEX);
        return false;
    }
    yield();
  }

  p = finger.image2Tz(slot);
  switch (p) {
    case FINGERPRINT_OK:
      Serial.println("[OK] Image converted to character template.");
      return true;
    case FINGERPRINT_IMAGEMESS:
      Serial.println("[ERROR] Image too messy. Press finger flat and steady.");
      return false;
    case FINGERPRINT_PACKETRECIEVEERR:
      Serial.println("[ERROR] UART communication error during conversion.");
      return false;
    case FINGERPRINT_FEATUREFAIL:
    case FINGERPRINT_INVALIDIMAGE:
      Serial.println("[ERROR] Could not extract enough fingerprint features.");
      return false;
    default:
      Serial.print("[ERROR] Conversion error code 0x");
      Serial.println(p, HEX);
      return false;
  }
}

void waitForFingerRemoval() {
  Serial.println("Remove your finger from the sensor...");
  delay(1200);
  int p = 0;
  while (p != FINGERPRINT_NOFINGER) {
    p = finger.getImage();
    delay(100);
    yield();
  }
  Serial.println("Finger removed.");
}

bool verifyStoredId(uint16_t expectedId) {
  if (finger.loadModel(expectedId) != FINGERPRINT_OK) {
    Serial.print("[FAIL] Could not verify stored template in slot #");
    Serial.println(expectedId);
    return false;
  }
  Serial.print("[OK] Template confirmed stored in sensor slot #");
  Serial.println(expectedId);

  Serial.println("Verification check: Place the SAME finger once more to confirm identification...");
  if (!captureToBuffer(1, "Waiting for verification finger...")) {
    return false;
  }

  uint8_t p = finger.fingerSearch();
  if (p == FINGERPRINT_OK && finger.fingerID == expectedId) {
    Serial.print("[VERIFIED] Sensor identified ID #");
    Serial.print(finger.fingerID);
    Serial.print(" (confidence score: ");
    Serial.print(finger.confidence);
    Serial.println(")");
    waitForFingerRemoval();
    return true;
  } else if (p == FINGERPRINT_OK) {
    Serial.print("[WARN] Finger matched a different ID (#");
    Serial.print(finger.fingerID);
    Serial.println(")! Use a distinct finger for each role.");
    waitForFingerRemoval();
    return false;
  } else {
    Serial.print("[FAIL] Live verification did not match ID #");
    Serial.println(expectedId);
    waitForFingerRemoval();
    return false;
  }
}

bool enrollIntoUnusedId(uint16_t id) {
  while (true) {
    Serial.print("\n--- Enrolling into unused ID #");
    Serial.print(id);
    Serial.println(" ---");

    if (!captureToBuffer(1, "1/2: Place your finger on the sensor...")) {
      Serial.println("Retrying capture...");
      delay(800);
      continue;
    }

    waitForFingerRemoval();

    if (!captureToBuffer(2, "2/2: Place the SAME finger on the sensor again...")) {
      Serial.println("Retrying enrollment from step 1/2...");
      delay(800);
      continue;
    }

    waitForFingerRemoval();

    Serial.println("Comparing both captures and creating model...");
    uint8_t p = finger.createModel();
    if (p == FINGERPRINT_OK) {
      Serial.println("[OK] Both captures matched. Fingerprint model created.");
    } else if (p == FINGERPRINT_ENROLLMISMATCH) {
      Serial.println("[FAIL] Captures did not match each other. Let's try again.");
      delay(800);
      continue;
    } else {
      Serial.print("[ERROR] createModel() failed (code 0x");
      Serial.print(p, HEX);
      Serial.println(")");
      delay(800);
      continue;
    }

    p = finger.storeModel(id);
    if (p == FINGERPRINT_OK) {
      Serial.print("[OK] Model stored at ID #");
      Serial.println(id);
    } else {
      Serial.print("[ERROR] storeModel() failed (code 0x");
      Serial.print(p, HEX);
      Serial.println(")");
      delay(800);
      continue;
    }

    if (verifyStoredId(id)) {
      return true;
    }
    Serial.println("Verification failed—please repeat enrollment for this ID.");
  }
}

void printSlotSummary() {
  finger.getTemplateCount();
  Serial.print("Stored Templates Before Registration: ");
  Serial.print(finger.templateCount);
  Serial.print(" / ");
  Serial.println(finger.capacity);

  Serial.print("Available unused slots (ID 1..10, excluding protected #1/#2): ");
  for (uint16_t id = 3; id <= 10; id++) {
    if (finger.loadModel(id) != FINGERPRINT_OK) {
      Serial.print("#");
      Serial.print(id);
      Serial.print(" ");
    }
    yield();
  }
  Serial.println();
}

void setup() {
  Serial.begin(115200);
  delay(600);

  Serial.println();
  Serial.println("====================================================");
  Serial.println("  DuoGuard - Stage 4: Fingerprint Registration      ");
  Serial.println("====================================================");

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
    Serial.println("[FAIL] Cannot communicate with AS608 sensor!");
    while (true) { delay(1000); }
  }

  finger.getParameters();
  Serial.println("[OK] Sensor communication verified.");
  printSlotSummary();

  // FIRST: Normal Fingerprint
  Serial.println("\n>>> STEP 1: REGISTER NORMAL FINGERPRINT <<<");
  enrolledNormalId = promptUnusedId("NORMAL authentication", SUGGESTED_NORMAL_ID, 0);
  if (enrollIntoUnusedId(enrolledNormalId)) {
    Serial.println("\n****************************************");
    Serial.println("NORMAL FINGERPRINT REGISTERED.");
    Serial.print("Assigned Normal ID: #");
    Serial.println(enrolledNormalId);
    Serial.println("****************************************");
  }

  // SECOND: Duress Fingerprint
  Serial.println("\n>>> STEP 2: REGISTER DURESS FINGERPRINT <<<");
  Serial.println("IMPORTANT: Use a DIFFERENT finger than your Normal finger!");
  enrolledDuressId = promptUnusedId("DURESS authentication", SUGGESTED_DURESS_ID, enrolledNormalId);
  if (enrollIntoUnusedId(enrolledDuressId)) {
    Serial.println("\n****************************************");
    Serial.println("DURESS FINGERPRINT REGISTERED.");
    Serial.print("Assigned Duress ID: #");
    Serial.println(enrolledDuressId);
    Serial.println("****************************************");
  }

  finger.getTemplateCount();
  Serial.println("\n====================================================");
  Serial.println("  STAGE 4 ENROLLMENT COMPLETE                       ");
  Serial.print("  Normal Fingerprint ID : #"); Serial.println(enrolledNormalId);
  Serial.print("  Duress Fingerprint ID : #"); Serial.println(enrolledDuressId);
  Serial.print("  Total Templates Stored: "); Serial.print(finger.templateCount);
  Serial.print(" / "); Serial.println(finger.capacity);
  Serial.println("====================================================");
}

void loop() {
  delay(2000);
}

