import React from "react";

/**
 * Smart Locker 3D Animation
 * Visually opens ONLY when state === "OPEN" (after verified backend lock_authorized === true).
 */
export default function LockerAnimation({ state = "LOCKED", userName = "Authorized User" }) {
  const frameClass = [
    "dg-locker-frame",
    state === "SCANNING" ? "is-scanning" : "",
    state === "OPEN" ? "is-open" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="dg-locker-stage">
      <div className={frameClass} aria-label={`Locker status ${state}`}>
        <div className="dg-locker-interior">
          <i className="bi bi-unlock-fill text-success fs-1 mb-2" />
          <div className="fw-bold text-success dg-mono small">ACCESS GRANTED</div>
          <div className="text-light small mt-1">Welcome, {userName}</div>
        </div>

        <div className="dg-locker-door">
          <div className="dg-locker-led" />
          <div className="dg-scanner-pad">
            <i className={`bi ${state === "OPEN" ? "bi-check-lg" : "bi-fingerprint"}`} />
          </div>
          <div className="text-center">
            <div className="dg-mono text-info fw-bold" style={{ fontSize: "0.75rem" }}>
              DUOGUARD LOCKER 01
            </div>
            <small className="text-secondary" style={{ fontSize: "0.7rem" }}>
              {state === "OPEN"
                ? "UNLOCKED"
                : state === "SCANNING"
                ? "SCANNING..."
                : "LOCKED"}
            </small>
          </div>
          <div className="dg-locker-bolt" />
        </div>
      </div>
    </div>
  );
}

