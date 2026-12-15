import React from "react";
import { Link } from "react-router-dom";

export default function LandingPage() {
  return (
    <div className="container py-5">
      <nav className="d-flex flex-wrap justify-content-between align-items-center gap-3 mb-5">
        <div className="d-flex align-items-center gap-3">
          <span className="dg-brand-icon">
            <i className="bi bi-fingerprint" />
          </span>
          <div>
            <div className="h4 mb-0 fw-bold text-white">DuoGuard</div>
            <small className="text-info dg-mono">SMART FINGERPRINT LOCKER SYSTEM</small>
          </div>
        </div>
        <div className="d-flex flex-wrap gap-2">
          <Link to="/locker" className="btn btn-primary btn-sm px-3">
            <i className="bi bi-safe me-1" /> Open Locker Terminal
          </Link>
          <Link to="/usb-monitor" className="btn btn-outline-light btn-sm px-3">
            <i className="bi bi-usb-plug me-1" /> USB Monitor
          </Link>
          <Link to="/admin/dashboard" className="btn btn-outline-info btn-sm px-3">
            <i className="bi bi-shield-lock me-1" /> SOC Admin
          </Link>
        </div>
      </nav>

      <div className="row align-items-center g-4 mb-5">
        <div className="col-lg-7">
          <span className="badge text-bg-dark border border-info-subtle text-info dg-mono mb-3 px-3 py-2">
            ESP8266 + AS608 + FLASK + REACT
          </span>
          <h1 className="display-5 fw-bold text-white mb-3">
            Dual-Fingerprint Locker Security with Silent Duress Protection
          </h1>
          <p className="lead text-secondary mb-4">
            DuoGuard separates everyday biometric locker access from emergency coercion defense.
            Templates stay strictly inside the optical sensor while every unlock decision is
            cryptographically verified by the backend.
          </p>
          <div className="d-flex flex-wrap gap-3">
            <Link to="/locker" className="btn btn-primary btn-lg px-4">
              <i className="bi bi-upc-scan me-2" /> Scan to Unlock Locker
            </Link>
            <Link to="/normal-portal" className="btn btn-outline-success btn-lg px-4">
              <i className="bi bi-person-check me-2" /> Normal Registration
            </Link>
            <Link to="/duress-portal" className="btn btn-outline-danger btn-lg px-4">
              <i className="bi bi-incognito me-2" /> Secret Registration
            </Link>
          </div>
        </div>

        <div className="col-lg-5">
          <div className="dg-card p-4">
            <h2 className="h5 text-white fw-semibold mb-3">
              <i className="bi bi-layers text-info me-2" /> Security Architecture
            </h2>
            <ul className="list-unstyled mb-0 d-grid gap-3 small">
              <li className="d-flex gap-2">
                <i className="bi bi-check-circle-fill text-success mt-1" />
                <span><strong>Zero Template Storage:</strong> Raw fingerprint images never leave the AS608 sensor.</span>
              </li>
              <li className="d-flex gap-2">
                <i className="bi bi-check-circle-fill text-info mt-1" />
                <span><strong>HMAC-SHA256 & Anti-Replay:</strong> Signed device packets with single-use nonces and short-lived challenges.</span>
              </li>
              <li className="d-flex gap-2">
                <i className="bi bi-check-circle-fill text-danger mt-1" />
                <span><strong>Silent Duress Alerts:</strong> Sends SMS & Email with verified Google Maps location without alerting an observer.</span>
              </li>
            </ul>
          </div>
        </div>
      </div>

      <div className="row g-4">
        <div className="col-md-6">
          <div className="dg-card p-4 h-100 border-success-subtle">
            <div className="d-flex align-items-center gap-2 text-success mb-2">
              <i className="bi bi-unlock-fill fs-4" />
              <h3 className="h5 mb-0 fw-semibold">Normal Authentication</h3>
            </div>
            <p className="text-secondary mb-0">
              Scanning an active Normal fingerprint verifies the slot on the backend, authorizes the
              electronic locker release, updates the OLED to <code>ACCESS GRANTED</code>, and plays the
              smart locker opening animation.
            </p>
          </div>
        </div>
        <div className="col-md-6">
          <div className="dg-card p-4 h-100 border-danger-subtle">
            <div className="d-flex align-items-center gap-2 text-danger mb-2">
              <i className="bi bi-shield-exclamation fs-4" />
              <h3 className="h5 mb-0 fw-semibold">Silent Duress Protection</h3>
            </div>
            <p className="text-secondary mb-0">
              Scanning a Secret Duress fingerprint keeps the locker locked, displays a calm neutral
              message on both screen and OLED, logs an incident with verified coordinates, and silently
              alerts administrators via SMS and Email.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}

