"""LAN UDP broadcast discovery responder so ESP8266 finds Flask on any local IP."""

import socket
import threading


def run_udp_discovery_server(listen_port: int, backend_port: int, stop_event: threading.Event | None = None) -> None:
    """Respond to 'DUOGUARD_DISCOVER' UDP broadcasts with 'DUOGUARD_SERVER:<backend_port>'."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.settimeout(1.0)
    try:
        sock.bind(("0.0.0.0", listen_port))
    except OSError:
        sock.close()
        return

    try:
        while not (stop_event and stop_event.is_set()):
            try:
                data, addr = sock.recvfrom(256)
            except socket.timeout:
                continue
            except OSError:
                break
            msg = data.decode("utf-8", errors="ignore").strip()
            if msg == "DUOGUARD_DISCOVER":
                reply = f"DUOGUARD_SERVER:{backend_port}".encode("utf-8")
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    pass
    finally:
        sock.close()


def start_udp_discovery_if_enabled(app) -> None:
    if app.config.get("TESTING"):
        return
    if not app.config.get("UDP_DISCOVERY_ENABLED", False):
        return
    listen_port = int(app.config.get("UDP_DISCOVERY_PORT", 5005))
    backend_port = int(app.config.get("PUBLIC_BACKEND_PORT", 5000))
    t = threading.Thread(
        target=run_udp_discovery_server,
        args=(listen_port, backend_port),
        daemon=True,
    )
    t.start()

