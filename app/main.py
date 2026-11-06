
import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from .database import Base, engine, get_db
from .models import Message, LoginAttempt, MessageRateLimit, Report, SenderInbox


BASE_DIR = Path(__file__).resolve().parent

session_secret = os.getenv("SECRET_KEY")

if not session_secret or len(session_secret) < 32:
    raise RuntimeError(
        "SECRET_KEY must be set and contain at least 32 characters."
    )

Base.metadata.create_all(bind=engine)

app = FastAPI(title=os.getenv("APP_NAME", "WhisperBox"))

app.add_middleware(
    SessionMiddleware,
    secret_key=session_secret,
    max_age=3600,
    same_site="lax",
    https_only=os.getenv("COOKIE_HTTPS_ONLY", "false").lower() == "true",
    session_cookie="whisperbox_session",
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=1500)
    instagram: Optional[str] = Field(default=None, max_length=80)
    inbox_token: Optional[str] = Field(default=None, min_length=1, max_length=128)


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=150)
    password: str = Field(min_length=1, max_length=150)


class ReplyIn(BaseModel):
    reply: str = Field(min_length=1, max_length=1500)

class ReportIn(BaseModel):
    reason: str = Field(min_length=1, max_length=100)
    details: Optional[str] = Field(default=None, max_length=1000)

def require_owner(request: Request):
    if not request.session.get("owner"):
        raise HTTPException(status_code=401, detail="Please log in.")
    return True


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_login_ip_hash(request: Request) -> str:
    if not request.client:
        raise HTTPException(
            status_code=503,
            detail="Cannot identify client."
        )

    client_ip = request.client.host

    return hmac.new(
        session_secret.encode("utf-8"),
        client_ip.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()


def get_login_attempt(db: Session, ip_hash: str, now: datetime):
    statement = pg_insert(LoginAttempt).values(
        ip_hash=ip_hash,
        failed_attempts=0,
        window_started_at=now,
        blocked_until=None
    ).on_conflict_do_nothing(index_elements=["ip_hash"])

    db.execute(statement)

    return db.execute(
        select(LoginAttempt)
        .where(LoginAttempt.ip_hash == ip_hash)
        .with_for_update()
    ).scalar_one()


def get_message_rate_limit(db: Session, ip_hash: str, now: datetime):
    statement = pg_insert(MessageRateLimit).values(
        ip_hash=ip_hash,
        message_count=0,
        window_started_at=now
    ).on_conflict_do_nothing(index_elements=["ip_hash"])

    db.execute(statement)

    return db.execute(
        select(MessageRateLimit)
        .where(MessageRateLimit.ip_hash == ip_hash)
        .with_for_update()
    ).scalar_one()


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")

@app.get("/privacy")
def privacy_page():
    return FileResponse(BASE_DIR / "static" / "privacy.html")

@app.get("/terms")
def terms_page():
    return FileResponse(BASE_DIR / "static" / "terms.html")

@app.get("/about")
def about_page():
    return FileResponse(BASE_DIR / "static" / "about.html")

@app.get("/contact")
def contact_page():
    return FileResponse(BASE_DIR / "static" / "contact.html")

@app.get("/my-whisperbox-panel")
def admin_page():
    return FileResponse(BASE_DIR / "static" / "admin.html")


@app.get("/reply/{token}")
def reply_page(token: str):
    return FileResponse(BASE_DIR / "static" / "reply.html")


@app.get("/api/profile")
def profile():
    return {
        "name": os.getenv("PROFILE_NAME", "Your Name"),
        "bio": os.getenv("PROFILE_BIO", "Ask me anything, anonymously."),
        "instagram": os.getenv("INSTAGRAM_PROFILE", "")
    }

@app.get("/ads.txt", response_class=PlainTextResponse)
def ads_txt():
    return "google.com, pub-9718143833972934, DIRECT, f08c47fec0942fa0"


@app.post("/api/messages")
def create_message(
    payload: MessageIn,
    request: Request,
    db: Session = Depends(get_db)
):
    body = payload.body.strip()

    if not body:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty."
        )

    instagram = (
        payload.instagram.strip().lstrip("@")
        if payload.instagram else None
    )

    if instagram == "":
        instagram = None

    now = datetime.now(timezone.utc)
    ip_hash = get_login_ip_hash(request)

    rate_limit = get_message_rate_limit(db, ip_hash, now)

    if now - rate_limit.window_started_at >= timedelta(minutes=15):
        rate_limit.message_count = 0
        rate_limit.window_started_at = now

    if rate_limit.message_count >= 5:
        remaining_seconds = max(
            0,
            int((
                rate_limit.window_started_at
                + timedelta(minutes=15)
                - now
            ).total_seconds())
        )

        db.commit()

        raise HTTPException(
            status_code=429,
            detail="You've reached the message limit. Please wait before sending again.",
            headers={"Retry-After": str(remaining_seconds)}
        )

    # Create or reuse the sender's private inbox token
    inbox_token = payload.inbox_token

    if inbox_token:
        inbox_hash = token_hash(inbox_token)

        sender_inbox = db.query(SenderInbox).filter(
            SenderInbox.token_hash == inbox_hash
        ).first()

        if not sender_inbox:
            raise HTTPException(
                status_code=403,
                detail="Invalid private inbox link. Please start a new inbox."
            )
    else:
        inbox_token = secrets.token_urlsafe(32)
        inbox_hash = token_hash(inbox_token)

        sender_inbox = SenderInbox(token_hash=inbox_hash)
        db.add(sender_inbox)

    # Create the individual message receipt token
    token = secrets.token_urlsafe(32)

    message = Message(
        body=body,
        sender_instagram=instagram,
        receipt_hash=token_hash(token),
        sender_inbox_hash=inbox_hash
    )

    rate_limit.message_count += 1

    db.add(message)
    db.commit()

    return {
        "ok": True,
        "receipt_url": f"/reply/{token}",
        "inbox_url": f"/static/my-messages.html?token={inbox_token}",
        "notice": "Save your private inbox link to see all your messages and replies."
    }


@app.get("/api/my-messages/{inbox_token}")
def get_my_messages(
    inbox_token: str,
    db: Session = Depends(get_db)
):
    inbox_hash = token_hash(inbox_token)

    sender_inbox = db.query(SenderInbox).filter(
        SenderInbox.token_hash == inbox_hash
    ).first()

    if not sender_inbox:
        raise HTTPException(
            status_code=403,
            detail="Invalid private inbox link."
        )

    messages = db.query(Message).filter(
        Message.sender_inbox_hash == inbox_hash
    ).order_by(Message.created_at.desc()).all()

    return {
        "ok": True,
        "messages": [
            {
                "id": message.id,
                "body": message.body,
                "reply": message.reply,
                "created_at": message.created_at.isoformat()
            }
            for message in messages
        ]
    }


@app.delete("/api/my-messages/{inbox_token}/{message_id}")
def delete_my_message(
    inbox_token: str,
    message_id: int,
    db: Session = Depends(get_db)
):
    inbox_hash = token_hash(inbox_token)

    sender_inbox = db.query(SenderInbox).filter(
        SenderInbox.token_hash == inbox_hash
    ).first()

    if not sender_inbox:
        raise HTTPException(
            status_code=403,
            detail="Invalid private inbox link."
        )

    message = db.query(Message).filter(
        Message.id == message_id,
        Message.sender_inbox_hash == inbox_hash
    ).first()

    if not message:
        raise HTTPException(
            status_code=404,
            detail="Message not found in this inbox."
        )

    db.delete(message)
    db.commit()

    return {"ok": True}


@app.get("/api/replies/{token}")
def read_reply(token: str, db: Session = Depends(get_db)):
    message = db.query(Message).filter(
        Message.receipt_hash == token_hash(token)
    ).first()

    if not message:
        raise HTTPException(
            status_code=404,
            detail="This private link is invalid."
        )

    return {
        "reply": message.reply,
        "has_reply": bool(message.reply)
    }

@app.post("/api/replies/{token}/report")
def report_reply(
    token: str,
    payload: ReportIn,
    db: Session = Depends(get_db)
):
    message = db.query(Message).filter(
        Message.receipt_hash == token_hash(token)
    ).first()

    if not message or not message.reply:
        raise HTTPException(
            status_code=404,
            detail="Reply not found."
        )

    allowed_reasons = {
        "Harassment",
        "Threats",
        "Hate speech",
        "Inappropriate content",
        "Other"
    }

    reason = payload.reason.strip()

    if reason not in allowed_reasons:
        raise HTTPException(
            status_code=400,
            detail="Invalid report reason."
        )

    existing = db.query(Report).filter(
        Report.message_id == message.id,
        Report.reporter_type == "visitor"
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="This reply has already been reported."
        )

    report = Report(
        message_id=message.id,
        reporter_type="visitor",
        reason=reason,
        details=payload.details.strip() if payload.details else None,
        message_snapshot=message.body,
        reply_snapshot=message.reply
    )

    db.add(report)
    db.commit()

    return {"ok": True, "notice": "Report submitted successfully."}

@app.post("/api/login")
def login(
    payload: LoginIn,
    request: Request,
    db: Session = Depends(get_db)
):
    expected_user = os.getenv("OWNER_USERNAME", "admin")
    expected_password = os.getenv("OWNER_PASSWORD", "")

    if not expected_password:
        raise HTTPException(
            status_code=503,
            detail="Owner password is not configured."
        )

    now = datetime.now(timezone.utc)
    ip_hash = get_login_ip_hash(request)

    attempt = get_login_attempt(db, ip_hash, now)

    if attempt.blocked_until and attempt.blocked_until > now:
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Try again after 15 minutes."
        )

    if now - attempt.window_started_at >= timedelta(minutes=15):
        attempt.failed_attempts = 0
        attempt.window_started_at = now
        attempt.blocked_until = None

    username_ok = secrets.compare_digest(
        payload.username.encode("utf-8"),
        expected_user.encode("utf-8")
    )

    password_ok = secrets.compare_digest(
        payload.password.encode("utf-8"),
        expected_password.encode("utf-8")
    )

    if not (username_ok and password_ok):
        attempt.failed_attempts += 1

        if attempt.failed_attempts >= 5:
            attempt.blocked_until = now + timedelta(minutes=15)

        db.commit()

        if attempt.failed_attempts >= 5:
            raise HTTPException(
                status_code=429,
                detail="Too many failed attempts. Try again after 15 minutes."
            )

        raise HTTPException(
            status_code=401,
            detail="Incorrect username or password."
        )

    attempt.failed_attempts = 0
    attempt.window_started_at = now
    attempt.blocked_until = None
    db.commit()

    request.session.clear()
    request.session["owner"] = True

    return {"ok": True}


@app.post("/api/logout")
def logout(
    request: Request,
    _: bool = Depends(require_owner)
):
    request.session.clear()
    return {"ok": True}


@app.get("/api/inbox")
def inbox(
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    rows = db.query(Message).order_by(
        Message.created_at.desc()
    ).all()

    return [{
        "id": m.id,
        "body": m.body,
        "instagram": m.sender_instagram,
        "reply": m.reply,
        "favorite": m.is_favorite,
        "created_at": m.created_at.isoformat()
    } for m in rows]

@app.get("/api/reports")
def get_reports(
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    reports = (
        db.query(Report)
        .order_by(Report.created_at.desc())
        .all()
    )

    return [
        {
            "id": report.id,
            "message_id": report.message_id,
            "reporter_type": report.reporter_type,
            "reason": report.reason,
            "details": report.details,
            "message_snapshot": report.message_snapshot,
            "reply_snapshot": report.reply_snapshot,
            "status": report.status,
            "created_at": report.created_at.isoformat()
        }
        for report in reports
    ]

@app.delete("/api/reports")
def clear_all_reports(
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    deleted_count = db.query(Report).delete(synchronize_session=False)
    db.commit()

    return {
        "ok": True,
        "deleted": deleted_count
    }

class ReportStatusUpdate(BaseModel):
    status: str


@app.patch("/api/reports/{report_id}/status")
def update_report_status(
    report_id: int,
    data: ReportStatusUpdate,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    if data.status not in ["pending", "reviewed", "resolved"]:
        raise HTTPException(
            status_code=400,
            detail="Invalid report status"
        )

    report = db.query(Report).filter(
        Report.id == report_id
    ).first()

    if not report:
        raise HTTPException(
            status_code=404,
            detail="Report not found"
        )

    report.status = data.status
    db.commit()

    return {
        "success": True,
        "id": report.id,
        "status": report.status
    }

@app.post("/api/messages/{message_id}/reply")
def send_reply(
    message_id: int,
    payload: ReplyIn,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    message = db.get(Message, message_id)

    if not message:
        raise HTTPException(
            status_code=404,
            detail="Message not found."
        )

    message.reply = payload.reply.strip()
    db.commit()

    return {
        "ok": True,
        "notice": "Reply saved. The sender can read it using their private receipt link."
    }


@app.post("/api/messages/{message_id}/favorite")
def toggle_favorite(
    message_id: int,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    message = db.get(Message, message_id)

    if not message:
        raise HTTPException(
            status_code=404,
            detail="Message not found."
        )

    message.is_favorite = not message.is_favorite
    db.commit()

    return {"favorite": message.is_favorite}

@app.post("/api/messages/{message_id}/report")
def report_message(
    message_id: int,
    payload: ReportIn,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    message = db.get(Message, message_id)

    if not message:
        raise HTTPException(
            status_code=404,
            detail="Message not found."
        )

    allowed_reasons = {
        "Spam",
        "Harassment",
        "Threats",
        "Hate speech",
        "Inappropriate content",
        "Other"
    }

    reason = payload.reason.strip()

    if reason not in allowed_reasons:
        raise HTTPException(
            status_code=400,
            detail="Invalid report reason."
        )

    existing = db.query(Report).filter(
        Report.message_id == message.id,
        Report.reporter_type == "owner"
    ).first()

    if existing:
        raise HTTPException(
            status_code=409,
            detail="This message has already been reported."
        )

    report = Report(
        message_id=message.id,
        reporter_type="owner",
        reason=reason,
        details=payload.details.strip() if payload.details else None,
        message_snapshot=message.body,
        reply_snapshot=message.reply
    )

    db.add(report)
    db.commit()

    return {"ok": True, "notice": "Report saved successfully."}

@app.delete("/api/messages/{message_id}")
def delete_message(
    message_id: int,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    message = db.get(Message, message_id)

    if not message:
        raise HTTPException(
            status_code=404,
            detail="Message not found."
        )

    db.delete(message)
    db.commit()

    return {"ok": True}

class BulkDeleteIn(BaseModel):
    message_ids: list[int]


@app.post("/api/messages/bulk-delete")
def bulk_delete_messages(
    data: BulkDeleteIn,
    _: bool = Depends(require_owner),
    db: Session = Depends(get_db)
):
    message_ids = data.message_ids

    if not message_ids or len(message_ids) > 100:
        raise HTTPException(
            status_code=400,
            detail="Select between 1 and 100 messages."
        )

    if any(message_id <= 0 for message_id in message_ids):
        raise HTTPException(
            status_code=400,
            detail="Invalid message ID."
        )

    if len(message_ids) != len(set(message_ids)):
        raise HTTPException(
            status_code=400,
            detail="Duplicate message IDs are not allowed."
        )

    messages = db.query(Message).filter(
        Message.id.in_(message_ids)
    ).all()

    if len(messages) != len(message_ids):
        raise HTTPException(
            status_code=404,
            detail="One or more messages were not found."
        )

    for message in messages:
        db.delete(message)

    db.commit()

    return {
        "ok": True,
        "deleted": len(messages)
    }
