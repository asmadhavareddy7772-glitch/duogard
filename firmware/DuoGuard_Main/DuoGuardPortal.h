#pragma once

#include <Arduino.h>
#include <DNSServer.h>
#include <EEPROM.h>
#include <ESP8266WebServer.h>
#include <ESP8266WiFi.h>
#include <WiFiUdp.h>

#include "DuoGuardConfig.h"

struct DuoGuardSettings {
  uint32_t magic;
  uint16_t version;
  char ssid[64];
  char password[64];
  char serverHost[96];
  uint16_t serverPort;
  char deviceId[48];
  char deviceSecret[96];
  uint32_t checksum;
};

class DuoGuardPortal {
public:
  DuoGuardSettings cfg;
  String activeHost;
  uint16_t activePort;
  bool apMode = false;
  bool _routesRegistered = false;
  unsigned long lastPortalHitMs = 0;
  String _cachedNetworksHtml = "";
  String lastFailureReason = "";

  bool isUserConfiguring() const {
    return apMode && lastPortalHitMs > 0 && (millis() - lastPortalHitMs) < 60000UL;
  }

  void refreshNetworkScanCache() {
    int netCount = WiFi.scanNetworks();
    String opts = "";
    for (int i = 0; i < netCount && i < 12; i++) {
      String s = WiFi.SSID(i);
      if (s.length() == 0) continue;
      opts += "<button type='button' class='pill' onclick=\"document.getElementById('ssid').value='" +
              htmlEscape(s) + "'\">" + htmlEscape(s) + " (" + String(WiFi.RSSI(i)) + " dBm)</button> ";
    }
    if (opts.length() == 0) {
      opts = "<span class='muted'>No 2.4 GHz networks cached. Tap Rescan or type SSID manually.</span>";
    }
    _cachedNetworksHtml = opts;
    WiFi.scanDelete();
  }

  DuoGuardPortal() : _server(80), activePort(FLASK_PORT) {
    memset(&cfg, 0, sizeof(cfg));
    activeHost = "";
  }

  void begin() {
    EEPROM.begin(512);
    if (!loadSettings()) {
      resetToDefaults();
      saveSettings();
    }
    sanitizeHost(cfg.serverHost, sizeof(cfg.serverHost));
    if (!isAutoHost()) {
      activeHost = String(cfg.serverHost);
      activePort = cfg.serverPort;
    }
  }

  bool hasSavedSsid() const {
    return strlen(cfg.ssid) > 0 && strcmp(cfg.ssid, "YOUR_WIFI_NAME") != 0 && strcmp(cfg.ssid, "2.4 GHz") != 0;
  }

  bool isAutoHost() const {
    String h = String(cfg.serverHost);
    h.trim();
    h.toUpperCase();
    return h.length() == 0 || h == "AUTO";
  }

  bool discoverServerUdp(unsigned long timeoutMs = 1500) {
    if (WiFi.status() != WL_CONNECTED) return false;
    WiFiUDP udp;
    if (!udp.begin(0)) return false;

    const uint8_t req[] = "DUOGUARD_DISCOVER";
    // Send both global broadcast and local subnet directed broadcast
    udp.beginPacket(IPAddress(255, 255, 255, 255), UDP_DISCOVER_PORT);
    udp.write(req, sizeof(req) - 1);
    udp.endPacket();

    uint32_t ip = (uint32_t)WiFi.localIP();
    uint32_t mask = (uint32_t)WiFi.subnetMask();
    IPAddress subnetBcast(ip | (~mask));
    udp.beginPacket(subnetBcast, UDP_DISCOVER_PORT);
    udp.write(req, sizeof(req) - 1);
    udp.endPacket();

    unsigned long start = millis();
    while (millis() - start < timeoutMs) {
      int pktLen = udp.parsePacket();
      if (pktLen > 0) {
        char buf[64];
        int n = udp.read(buf, sizeof(buf) - 1);
        if (n > 0) {
          buf[n] = '\0';
          String msg = String(buf);
          msg.trim();
          if (msg.startsWith("DUOGUARD_SERVER:")) {
            int p = msg.substring(16).toInt();
            if (p > 0 && p <= 65535) {
              activeHost = udp.remoteIP().toString();
              activePort = (uint16_t)p;
              udp.stop();
              Serial.print("[DISCOVERY] Found Flask server at http://");
              Serial.print(activeHost);
              Serial.print(":");
              Serial.println(activePort);
              return true;
            }
          }
        }
      }
      delay(25);
      yield();
    }
    udp.stop();
    return false;
  }

  void stopSoftAp() {
    if (apMode) {
      _dns.stop();
      WiFi.softAPdisconnect(true);
      WiFi.mode(WIFI_STA);
      apMode = false;
      Serial.println("[PORTAL] SoftAP closed (Wi-Fi STA active)");
    }
  }

  void startWebPortal(bool startSoftAp) {
    if (startSoftAp && !apMode) {
      apMode = true;
      WiFi.mode(WIFI_AP_STA);
      refreshNetworkScanCache();
      WiFi.softAP(PORTAL_AP_SSID);
      delay(120);
      _dns.start(53, "*", WiFi.softAPIP());
      Serial.print("[PORTAL] SoftAP active: ");
      Serial.print(PORTAL_AP_SSID);
      Serial.print(" @ http://");
      Serial.println(WiFi.softAPIP());
    } else if (!startSoftAp && apMode) {
      stopSoftAp();
    }

    if (!_routesRegistered) {
      _routesRegistered = true;
      _server.on("/", HTTP_GET, [this]() { this->handleRoot(); });
      _server.on("/scan", HTTP_GET, [this]() {
        this->lastPortalHitMs = millis();
        this->refreshNetworkScanCache();
        this->handleRoot();
      });
      _server.on("/favicon.ico", HTTP_GET, [this]() { this->_server.send(204, "text/plain", ""); });
      _server.on("/save", HTTP_POST, [this]() { this->handleSave(); });
      _server.on("/discover", HTTP_POST, [this]() {
        bool ok = this->discoverServerUdp(1800);
        String msg = ok ? ("Discovered server at http://" + this->activeHost + ":" + String(this->activePort))
                        : "No Flask UDP responder replied on LAN port 5005. Ensure Flask is running on the same Wi-Fi.";
        this->_server.send(200, "text/html",
                           "<html><body style='background:#0b1120;color:#e2e8f0;font-family:sans-serif;padding:24px'>"
                           "<h3>Server Auto-Discovery</h3><p>" +
                               msg + "</p><a href='/' style='color:#38bdf8'>Back</a></body></html>");
      });
      _server.onNotFound([this]() {
        this->_server.sendHeader("Location", "http://192.168.4.1/", true);
        this->_server.send(302, "text/plain", "");
      });
      _server.begin();
    }
  }

  void handleClients() {
    if (apMode) _dns.processNextRequest();
    _server.handleClient();
  }

private:
  static const uint32_t MAGIC = 0x44475632UL;
  static const uint16_t VERSION = 2;
  ESP8266WebServer _server;
  DNSServer _dns;

  uint32_t computeChecksum(const DuoGuardSettings &s) const {
    const uint8_t *p = (const uint8_t *)&s;
    size_t len = sizeof(DuoGuardSettings) - sizeof(uint32_t);
    uint32_t hash = 2166136261UL;
    for (size_t i = 0; i < len; i++) {
      hash ^= p[i];
      hash *= 16777619UL;
    }
    return hash;
  }

  bool loadSettings() {
    EEPROM.get(0, cfg);
    if (cfg.magic != MAGIC || cfg.version != VERSION) return false;
    return cfg.checksum == computeChecksum(cfg);
  }

  void saveSettings() {
    cfg.magic = MAGIC;
    cfg.version = VERSION;
    cfg.checksum = computeChecksum(cfg);
    EEPROM.put(0, cfg);
    EEPROM.commit();
  }

  void resetToDefaults() {
    memset(&cfg, 0, sizeof(cfg));
    strncpy(cfg.ssid, WIFI_SSID, sizeof(cfg.ssid) - 1);
    strncpy(cfg.password, WIFI_PASSWORD, sizeof(cfg.password) - 1);
    strncpy(cfg.serverHost, FLASK_HOST, sizeof(cfg.serverHost) - 1);
    cfg.serverPort = FLASK_PORT;
    strncpy(cfg.deviceId, DEVICE_ID, sizeof(cfg.deviceId) - 1);
    strncpy(cfg.deviceSecret, DEVICE_SECRET, sizeof(cfg.deviceSecret) - 1);
  }

  void sanitizeHost(char *buf, size_t maxLen) {
    String s = String(buf);
    s.trim();
    if (s.startsWith("http://")) s = s.substring(7);
    else if (s.startsWith("https://")) s = s.substring(8);
    int slash = s.indexOf('/');
    if (slash > 0) s = s.substring(0, slash);
    strncpy(buf, s.c_str(), maxLen - 1);
    buf[maxLen - 1] = '\0';
  }

  String htmlEscape(const String &in) {
    String out;
    out.reserve(in.length() + 12);
    for (size_t i = 0; i < in.length(); i++) {
      char c = in[i];
      if (c == '&') out += "&amp;";
      else if (c == '<') out += "&lt;";
      else if (c == '>') out += "&gt;";
      else if (c == '"') out += "&quot;";
      else if (c == '\'') out += "&#39;";
      else out += c;
    }
    return out;
  }

  void handleRoot() {
    lastPortalHitMs = millis();
    if (_cachedNetworksHtml.length() == 0 && WiFi.status() == WL_CONNECTED) {
      refreshNetworkScanCache();
    }
    String netOptions = _cachedNetworksHtml.length() > 0
                            ? _cachedNetworksHtml
                            : "<span class='muted'>Tap Rescan Wi-Fi below or enter your 2.4 GHz SSID.</span>";

    String statusLine = (WiFi.status() == WL_CONNECTED)
                            ? ("Connected to <b>" + htmlEscape(WiFi.SSID()) + "</b> | IP: <code>" + WiFi.localIP().toString() + "</code>")
                            : ("Not connected to Wi-Fi (SoftAP Setup Mode)" +
                               (lastFailureReason.length() > 0 ? ("<br><span style='color:#f87171'>Last Wi-Fi result: " + htmlEscape(lastFailureReason) + "</span>") : String("")));
    String targetLine = activeHost.length() > 0 ? ("http://" + htmlEscape(activeHost) + ":" + String(activePort)) : "Pending discovery / not set";

    String html =
        "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>DuoGuard Wi-Fi & Server Setup</title>"
        "<style>"
        "body{margin:0;background:#09111f;color:#e2e8f0;font-family:system-ui,-apple-system,sans-serif;padding:18px}"
        ".card{max-width:520px;margin:0 auto;background:#111c33;border:1px solid #243659;border-radius:14px;padding:20px}"
        "h2{margin:0 0 6px;color:#38bdf8} .muted{color:#94a3b8;font-size:13px}"
        "label{display:block;margin-top:12px;font-size:13px;color:#cbd5e1;font-weight:600}"
        "input{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;border:1px solid #334155;background:#0b1325;color:#fff;margin-top:4px}"
        ".btn{margin-top:16px;width:100%;padding:12px;border:0;border-radius:8px;background:#2563eb;color:#fff;font-weight:700;cursor:pointer}"
        ".btn2{margin-top:10px;width:100%;padding:10px;border:1px solid #38bdf8;border-radius:8px;background:transparent;color:#38bdf8;font-weight:600;cursor:pointer;display:block;text-align:center;text-decoration:none;box-sizing:border-box}"
        ".pill{margin:4px 4px 0 0;padding:5px 10px;border-radius:999px;border:1px solid #334155;background:#1e293b;color:#e2e8f0;cursor:pointer;font-size:12px}"
        ".box{background:#0b1325;border:1px solid #1e293b;border-radius:8px;padding:10px;margin:10px 0;font-size:13px}"
        "</style></head><body><div class='card'>"
        "<h2>DuoGuard Hardware Setup</h2>"
        "<div class='muted'>Configure any 2.4 GHz Wi-Fi network and any Flask server IP/host.</div>"
        "<div class='box'><div>Wi-Fi: " + statusLine + "</div><div style='margin-top:4px'>Active Server: <code>" + targetLine + "</code></div></div>"
        "<form method='POST' action='/save'>"
        "<label>Nearby 2.4 GHz Wi-Fi Networks (tap to select) — <a href='/scan' style='color:#38bdf8'>Rescan</a></label><div>" + netOptions + "</div>"
        "<label>Wi-Fi SSID (2.4 GHz)</label><input id='ssid' name='ssid' value='" + htmlEscape(String(cfg.ssid)) + "' required>"
        "<label>Wi-Fi Password (leave blank for open network)</label><input name='password' type='password' value='" + htmlEscape(String(cfg.password)) + "'>"
        "<label>Server Host / IP (enter <code>AUTO</code> for automatic discovery on any Wi-Fi)</label>"
        "<input name='server_host' value='" + htmlEscape(String(cfg.serverHost)) + "' placeholder='AUTO or 192.168.1.25'>"
        "<label>Server Port</label><input name='server_port' type='number' min='1' max='65535' value='" + String(cfg.serverPort) + "'>"
        "<label>Device ID</label><input name='device_id' value='" + htmlEscape(String(cfg.deviceId)) + "' required>"
        "<label>Device HMAC Secret</label><input name='device_secret' value='" + htmlEscape(String(cfg.deviceSecret)) + "' required>"
        "<button class='btn' type='submit'>Save Configuration & Connect</button>"
        "</form>"
        "<form method='POST' action='/discover'><button class='btn2' type='submit'>Test UDP Server Auto-Discovery Now</button></form>"
        "</div></body></html>";
    _server.send(200, "text/html", html);
  }

  void handleSave() {
    String s = _server.arg("ssid");
    String p = _server.arg("password");
    String h = _server.arg("server_host");
    int port = _server.arg("server_port").toInt();
    String did = _server.arg("device_id");
    String dsec = _server.arg("device_secret");

    s.trim();
    h.trim();
    did.trim();
    dsec.trim();
    if (h.startsWith("https://")) {
      _server.send(400, "text/html",
                   "<html><body style='background:#09111f;color:#fca5a5;font-family:sans-serif;padding:24px'>"
                   "<h3>HTTPS Not Supported on esp8266 Core 2.0.0</h3>"
                   "<p>Your compiled Arduino core (2.0.0) supports HTTP LAN targets or a local HTTP relay. "
                   "Enter <b>AUTO</b> or your local LAN IP (e.g. 192.168.x.x).</p>"
                   "<a href='/' style='color:#38bdf8'>Back</a></body></html>");
      return;
    }
    if (h.startsWith("http://")) h = h.substring(7);
    int slash = h.indexOf('/');
    if (slash > 0) h = h.substring(0, slash);
    int colon = h.indexOf(':');
    if (colon > 0) {
      int parsedPort = h.substring(colon + 1).toInt();
      if (parsedPort > 0 && parsedPort <= 65535) port = parsedPort;
      h = h.substring(0, colon);
    }

    String hLower = h;
    hLower.toLowerCase();
    if (hLower == "localhost" || hLower == "127.0.0.1" || hLower == "::1") {
      _server.send(400, "text/html",
                   "<html><body style='background:#09111f;color:#fca5a5;font-family:sans-serif;padding:24px'>"
                   "<h3>Invalid Server Host for ESP8266</h3>"
                   "<p><b>127.0.0.1 / localhost</b> refers to the ESP8266 itself, not your computer! "
                   "Enter <b>AUTO</b> for automatic discovery or your computer's Wi-Fi IPv4 address.</p>"
                   "<a href='/' style='color:#38bdf8'>Back</a></body></html>");
      return;
    }

    if (port <= 0 || port > 65535) port = 5000;
    if (h.length() == 0) h = "AUTO";

    strncpy(cfg.ssid, s.c_str(), sizeof(cfg.ssid) - 1);
    strncpy(cfg.password, p.c_str(), sizeof(cfg.password) - 1);
    strncpy(cfg.serverHost, h.c_str(), sizeof(cfg.serverHost) - 1);
    sanitizeHost(cfg.serverHost, sizeof(cfg.serverHost));
    cfg.serverPort = (uint16_t)port;
    if (did.length() > 0) strncpy(cfg.deviceId, did.c_str(), sizeof(cfg.deviceId) - 1);
    if (dsec.length() > 0) strncpy(cfg.deviceSecret, dsec.c_str(), sizeof(cfg.deviceSecret) - 1);
    saveSettings();
    Serial.print("[PORTAL] Saved Wi-Fi SSID=");
    Serial.print(cfg.ssid);
    Serial.print(" Server=");
    Serial.print(cfg.serverHost);
    Serial.print(":");
    Serial.println(cfg.serverPort);

    _server.sendHeader("Connection", "close");
    _server.send(200, "text/html",
                 "<html><body style='background:#09111f;color:#e2e8f0;font-family:sans-serif;padding:24px'>"
                 "<h2 style='color:#4ade80'>Saved!</h2>"
                 "<p>ESP8266 is connecting to <b>" + htmlEscape(String(cfg.ssid)) + "</b> (re-enable your hotspot if using mobile hotspot)...</p>"
                 "</body></html>");
    for (int i = 0; i < 25; i++) {
      _server.handleClient();
      delay(30);
      yield();
    }
    ESP.restart();
  }
};

