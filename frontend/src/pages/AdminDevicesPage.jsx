import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import AdminLayout from "../components/AdminLayout";
import { apiRequest, formatTimestamp, getToken } from "../services/api";

export default function AdminDevicesPage() {
  const navigate = useNavigate();
  const [devices, setDevices] = useState([]);

  const load = async () => {
    const res = await apiRequest("/api/devices", { authArea: "admin" });
    if (res.status === 401 || res.status === 403) {
      navigate("/admin/login");
      return;
    }
    if (res.ok) setDevices(res.data.devices || []);
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);

  return (
    <AdminLayout title="Device Management" subtitle="NodeMCU connectivity, AS608 sensor health, OLED, and locker actuator status">
      <div className="row g-3">
        {devices.map((d) => (
          <div className="col-lg-6" key={d.device_id}>
            <div className="dg-card p-4">
              <div className="d-flex justify-content-between align-items-start mb-3">
                <div>
                  <h2 className="h5 text-white mb-0">{d.device_name}</h2>
                  <code className="text-info">{d.device_id}</code>
                </div>
                <span className={`badge ${d.nodemcu_status === "ONLINE" ? "dg-badge-normal" : "dg-badge-unknown"}`}>
                  {d.nodemcu_status}
                </span>
              </div>

              <div className="row g-2 small dg-mono">
                <div className="col-6"><span className="text-secondary">AS608 Sensor:</span> <span className={d.sensor_status === "CONNECTED" ? "text-success" : "text-danger"}>{d.sensor_status}</span></div>
                <div className="col-6"><span className="text-secondary">Wi-Fi Link:</span> <span className={d.wifi_status === "CONNECTED" ? "text-success" : "text-danger"}>{d.wifi_status}{d.wifi_ssid ? ` (${d.wifi_ssid})` : ""}</span></div>
                <div className="col-6"><span className="text-secondary">OLED Display:</span> <span className="text-info">{d.oled_status}</span></div>
                <div className="col-6"><span className="text-secondary">Locker State:</span> <span className="text-info">{d.locker_status || "LOCKED"}</span></div>
                <div className="col-6"><span className="text-secondary">Sensor Capacity:</span> {d.sensor_capacity} slots</div>
                <div className="col-6"><span className="text-secondary">IP Address:</span> {d.ip_address || "—"}</div>
                <div className="col-6"><span className="text-secondary">Scan Stage:</span> <span className="text-info">{d.scan_stage || "IDLE"}</span></div>
                <div className="col-6"><span className="text-secondary">Firmware:</span> {d.firmware_version}</div>
                <div className="col-12 text-secondary">Diagnostic: <span className="text-light">{d.sensor_detail || "—"}</span></div>
                <div className="col-12 pt-2 border-top border-secondary-subtle text-secondary">
                  Last Heartbeat: <span className="text-light">{formatTimestamp(d.last_heartbeat_at)}</span>
                </div>
                <div className="col-12 text-secondary">
                  Last Scan: <span className="text-light">{d.last_scan_at ? `${d.last_scan_result} (${formatTimestamp(d.last_scan_at)})` : "None yet"}</span>
                </div>
              </div>
            </div>
          </div>
        ))}
      </div>
    </AdminLayout>
  );
}

