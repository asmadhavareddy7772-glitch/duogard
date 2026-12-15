# DuoGuard — GitHub Pages & Render Cloud Deployment Guide

## 1. Architecture Split (Static Frontend vs. Dynamic Backend)

* **GitHub Pages** hosts ONLY the static React production bundle (`frontend/dist/`). It never runs Python and never stores API keys or passwords.
* **Render** hosts the Python Flask REST API (`backend/app.py` via `gunicorn`) and **PostgreSQL** database (`DATABASE_URL`).

---

## 2. Free-Tier Limitations (Important)

1. **Render Free Web Service Spin-Down:** Free services sleep after ~15 minutes without HTTP traffic. The first request after sleeping takes ~30–50 seconds to wake up; the ESP8266 may experience one initial timeout while Render boots.
2. **Render Free PostgreSQL Retention:** Free Render Postgres databases have an expiration period (typically 30 days on current free plans). For longer persistence without upgrading, point `DATABASE_URL` to a persistent free-tier Postgres service (such as Neon or Supabase) or upgrade to a paid Render plan.
3. **ESP8266 `2.0.0` TLS Note:** Render serves APIs over HTTPS. The legacy `esp8266` Arduino core `2.0.0` lacks modern BearSSL SNI TLS; for direct ESP8266 → Render HTTPS calls, upgrade the Arduino `esp8266` board core to `3.x` (`WiFiClientSecure`) or run a local HTTPS-forwarding proxy during demos.

---

## 3. Step-by-Step Cloud Deployment

### Step 1: Push Source Code to GitHub
Ensure `.env`, `backend/.env`, `frontend/.env`, `.venv/`, `frontend/node_modules/`, and `database/*.db` are NOT committed (already listed in `.gitignore`).

### Step 2: Deploy Backend + PostgreSQL on Render
1. In Render Dashboard, click **New → Blueprint** and select your GitHub repository (Render reads [render.yaml](../render.yaml)).
2. Set the secret environment variables in Render (`sync: false` entries):
   * `DEFAULT_SOC_ADMIN_PASSWORD`, `DEFAULT_NORMAL_ADMIN_PASSWORD`, `DEFAULT_DURESS_ADMIN_PASSWORD`
   * `DEFAULT_DEVICE_SECRET`
   * `CORS_ORIGINS` → `https://<YOUR_GITHUB_USERNAME>.github.io`
   * `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER` (or `FAST2SMS_API_KEY`)
   * `SMTP_USERNAME`, `SMTP_PASSWORD` (Google App Password for Gmail SMTP)
3. Once live, verify `https://<your-render-service>.onrender.com/api/health` returns `200 OK`.

### Step 3: Deploy React Frontend to GitHub Pages
1. In your GitHub repo: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
2. In **Settings → Secrets and variables → Actions → Variables**, add:
   * `VITE_API_BASE_URL` = `https://<your-render-service>.onrender.com`
3. Push to `main` (or trigger `.github/workflows/deploy-frontend.yml` manually under **Actions**).

