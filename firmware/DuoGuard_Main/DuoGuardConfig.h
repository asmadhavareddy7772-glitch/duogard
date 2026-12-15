#ifndef DUOGUARD_CONFIG_H
#define DUOGUARD_CONFIG_H

// ============================================================================
// 0. HARDWARE TRANSPORT MODE
// ============================================================================
// true  = USB-to-Render Bridge (COM port -> Python relay -> Render Cloud, NO Wi-Fi needed)
// false = Direct ESP8266 Wi-Fi mode (2.4 GHz Wi-Fi -> LAN HTTP server)
#define USB_BRIDGE_MODE true

// ============================================================================
// 1. UNIVERSAL WI-FI CREDENTIALS (used only when USB_BRIDGE_MODE is false)
// ============================================================================
// Leave "" to configure any 2.4 GHz network via phone at "DuoGuard-Setup" (192.168.4.1)
#define WIFI_SSID       ""
#define WIFI_PASSWORD   ""

// ============================================================================
// 2. UNIVERSAL FLASK SERVER TARGET ("AUTO" = UDP Auto-Discover on any LAN)
// ============================================================================
// Leave "AUTO" to find Flask automatically on any Wi-Fi IP, or enter a server IP/host
#define FLASK_HOST          "AUTO"
#define FLASK_PORT          5000
#define UDP_DISCOVER_PORT   5005
#define PORTAL_AP_SSID      "DuoGuard-Setup"
#define SETUP_BTN_PIN       D3   // Hold NodeMCU FLASH button ~2s after boot for Wi-Fi Setup

// ============================================================================
// 3. DEVICE CREDENTIALS (Must match backend/.env or .env)
// ============================================================================
#define DEVICE_ID       "duoguard-locker-01"
#define DEVICE_SECRET   "replace-with-random-device-hmac-secret"
#define FIRMWARE_VER    "duoguard-main-2.4-usb"

// ============================================================================
// 4. VERIFIED HARDWARE PINS
// ============================================================================
#define OLED_SDA_PIN    D2
#define OLED_SCL_PIN    D1
#define FP_RX_PIN       D6
#define FP_TX_PIN       D5
#define FP_BAUD_RATE    57600

// Optional Electronic Lock Actuator (Relay / Solenoid driver on D7 / GPIO13)
// Keep LOCK_RELAY_ATTACHED = false while no physical relay/solenoid is wired.
#define LOCK_RELAY_PIN       D7
#define LOCK_RELAY_ATTACHED  false
#define LOCK_ACTIVE_HIGH     true
#define LOCK_OPEN_MS         4000UL

// ============================================================================
// 5. POLLING INTERVALS (ms)
// ============================================================================
#define HEARTBEAT_INTERVAL_MS   10000UL
#define POLL_INTERVAL_MS         1500UL
#define WIFI_RETRY_DELAY_MS      3000UL

#endif

