import React from "react";
import { HashRouter, Navigate, Route, Routes } from "react-router-dom";
import LandingPage from "./pages/LandingPage";
import LockerTerminalPage from "./pages/LockerTerminalPage";
import MonitorPage from "./pages/MonitorPage";
import LoginPortalPage from "./pages/LoginPortalPage";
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

        {/* Registration Portals (direct locally; login enforced if REQUIRE_ADMIN_LOGIN=true) */}
        <Route
          path="/registrar/normal-login"
          element={
            <LoginPortalPage
              title="Normal Fingerprint Registration Login"
              subtitle="Authorized administrator access for normal locker users"
              endpoint="/api/auth/normal/login"
              authArea="normal"
              redirectTo="/normal-portal"
              accentClass="text-success"
              icon="bi-person-check"
              defaultUsername="normal_admin"
            />
          }
        />
        <Route path="/normal-portal" element={<NormalRegistrationPage />} />

        <Route
          path="/duress-login"
          element={
            <LoginPortalPage
              title="Secret Duress Registration Login"
              subtitle="Restricted portal for covert duress fingerprint enrollment"
              endpoint="/api/auth/duress/login"
              authArea="duress"
              redirectTo="/duress-portal"
              accentClass="text-danger"
              icon="bi-incognito"
              defaultUsername="duress_admin"
            />
          }
        />
        <Route path="/duress-portal" element={<DuressRegistrationPage />} />

        {/* SOC Administrator Console */}
        <Route
          path="/admin/login"
          element={
            <LoginPortalPage
              title="SOC Administrator Login"
              subtitle="DuoGuard Security Operations Center"
              endpoint="/api/auth/admin/login"
              authArea="admin"
              redirectTo="/admin/dashboard"
              accentClass="text-info"
              icon="bi-shield-lock"
              defaultUsername="admin"
            />
          }
        />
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
