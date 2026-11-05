# WhisperBox

A starter anonymous-message website built with FastAPI, SQLAlchemy, and a dark purple HTML/CSS/JS frontend.

## Features in this first milestone
- Public profile and anonymous message form
- Optional Instagram username supplied voluntarily by the sender
- Random question dice
- Owner login using credentials from `.env`
- Private inbox, favourite, delete, and private replies
- Secret receipt link for a sender to check their reply
- SQLite for local development; PostgreSQL (Neon) via `DATABASE_URL` for deployment

## 1. Requirements
- Python 3.10+
- A terminal (PowerShell on Windows is fine)

## 2. Install
```bash
python -m venv .venv
```
Windows PowerShell:
```powershell
.venv\Scripts\Activate.ps1
```
macOS/Linux:
```bash
source .venv/bin/activate
```
Then:
```bash
pip install -r requirements.txt
copy .env.example .env
```
On macOS/Linux use `cp .env.example .env`.

Edit `.env`. Set a long random `SECRET_KEY`, a strong `OWNER_PASSWORD`, your display name and bio.

## 3. Run locally
```bash
uvicorn app.main:app --reload
```
Open:
- Public profile: http://127.0.0.1:8000
- Owner inbox: http://127.0.0.1:8000/admin

## 4. PostgreSQL (Neon)
Create a PostgreSQL project in Neon and copy its connection string. Set `DATABASE_URL` in `.env` or in your hosting provider's environment variables. Use the SQLAlchemy psycopg format:
```text
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require
```
The app creates its table automatically on first startup.

## 5. Before public deployment
This is a learning/MVP starter, not yet a hardened production service. Before sharing publicly:
- Deploy behind HTTPS and set `COOKIE_HTTPS_ONLY=true`.
- Set a unique, long `SECRET_KEY` and strong owner password.
- Add rate limiting and spam protection (CAPTCHA or equivalent).
- Add CSRF protection for authenticated state-changing requests.
- Add database backups and a retention/deletion policy.
- Configure trusted hosts and production logging.
- Do not promise that anonymous messages are untraceable; hosting providers may retain operational logs.
- Never ask for Instagram passwords or attempt to discover a sender's Instagram identity. The optional username field is voluntary.

## Privacy behaviour
The optional Instagram username is stored only if the sender enters it. It is visible in the owner inbox, not on the public profile. The private receipt URL contains a random secret token; anyone who has that URL can view the reply, so senders should keep it private.
