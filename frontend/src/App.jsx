import React from "react";
import { HashRouter, Navigate, Route, Routes } from "react-router-dom";
import LandingPage from "./pages/LandingPage";
import LockerTerminalPage from "./pages/LockerTerminalPage";
import MonitorPage from "./pages/MonitorPage";
import NormalRegistrationPage from "./pages/NormalRegistrationPage";
import DuressRegistrationPage from "./pages/DuressRegistrationPage";
import AdminDashboardPage from "./pages/AdminDashboardPage";
import AdminHistoryPage from "./pages/AdminHistoryPage";
import AdminIncidentsPage from "./pages/AdminIncidentsPage";
import AdminDevicesPage from "./pages/AdminDevicesPage";
import AdminSettingsPage from "./pages/AdminSettingsPage";

export default function App() {
  return (
    <HashRouter>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/usb-monitor" element={<MonitorPage />} />
        <Route path="/locker" element={<LockerTerminalPage />} />
        <Route path="/fingerprint-login" element={<LockerTerminalPage />} />
        <Route path="/normal-login" element={<LockerTerminalPage portalTitle="FINGERPRINT LOGIN" />} />
        <Route path="/secret-login" element={<LockerTerminalPage portalTitle="FINGERPRINT LOGIN" />} />

        {/* Registration Portals (direct access without login) */}
        <Route path="/registrar/normal-login" element={<Navigate to="/normal-portal" replace />} />
        <Route path="/normal-portal" element={<NormalRegistrationPage />} />

        <Route path="/duress-login" element={<Navigate to="/duress-portal" replace />} />
        <Route path="/duress-portal" element={<DuressRegistrationPage />} />

        {/* SOC Administrator Console */}
        <Route path="/admin/login" element={<Navigate to="/admin/dashboard" replace />} />
        <Route path="/admin/dashboard" element={<AdminDashboardPage />} />
        <Route path="/admin/history" element={<AdminHistoryPage />} />
        <Route path="/admin/incidents" element={<AdminIncidentsPage />} />
        <Route path="/admin/devices" element={<AdminDevicesPage />} />
        <Route path="/admin/settings" element={<AdminSettingsPage />} />

        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </HashRouter>
  );
}
