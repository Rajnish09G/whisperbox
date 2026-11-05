import hashlib
import os
import secrets
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from .database import Base, engine, get_db
from .models import Message

BASE_DIR = Path(__file__).resolve().parent
Base.metadata.create_all(bind=engine)

app = FastAPI(title=os.getenv("APP_NAME", "WhisperBox"))
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SECRET_KEY", "development-only-change-me"),
    same_site="lax",
    https_only=os.getenv("COOKIE_HTTPS_ONLY", "false").lower() == "true",
)
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=1500)
    instagram: Optional[str] = Field(default=None, max_length=80)

class LoginIn(BaseModel):
    username: str
    password: str

class ReplyIn(BaseModel):
    reply: str = Field(min_length=1, max_length=1500)

def require_owner(request: Request):
    if not request.session.get("owner"):
        raise HTTPException(status_code=401, detail="Please log in.")
    return True

def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")

@app.get("/admin")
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

@app.post("/api/messages")
def create_message(payload: MessageIn, db: Session = Depends(get_db)):
    body = payload.body.strip()
    if not body:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    instagram = payload.instagram.strip().lstrip("@") if payload.instagram else None
    if instagram == "":
        instagram = None
    token = secrets.token_urlsafe(32)
    message = Message(
        body=body,
        sender_instagram=instagram,
        receipt_hash=token_hash(token)
    )
    db.add(message)
    db.commit()
    return {
        "ok": True,
        "receipt_url": f"/reply/{token}",
        "notice": "Save this private link to check whether a reply arrives."
    }

@app.get("/api/replies/{token}")
def read_reply(token: str, db: Session = Depends(get_db)):
    message = db.query(Message).filter(Message.receipt_hash == token_hash(token)).first()
    if not message:
        raise HTTPException(status_code=404, detail="This private link is invalid.")
    return {"reply": message.reply, "has_reply": bool(message.reply)}

@app.post("/api/login")
def login(payload: LoginIn, request: Request):
    expected_user = os.getenv("OWNER_USERNAME", "admin")
    expected_password = os.getenv("OWNER_PASSWORD", "")
    if not expected_password:
        raise HTTPException(status_code=503, detail="Set OWNER_PASSWORD in your .env file.")
    if not (secrets.compare_digest(payload.username, expected_user)
            and secrets.compare_digest(payload.password, expected_password)):
        raise HTTPException(status_code=401, detail="Incorrect username or password.")
    request.session["owner"] = True
    return {"ok": True}

@app.post("/api/logout")
def logout(request: Request, _: bool = Depends(require_owner)):
    request.session.clear()
    return {"ok": True}

@app.get("/api/inbox")
def inbox(_: bool = Depends(require_owner), db: Session = Depends(get_db)):
    rows = db.query(Message).order_by(Message.created_at.desc()).all()
    return [{
        "id": m.id,
        "body": m.body,
        "instagram": m.sender_instagram,
        "reply": m.reply,
        "favorite": m.is_favorite,
        "created_at": m.created_at.isoformat()
    } for m in rows]

@app.post("/api/messages/{message_id}/reply")
def send_reply(message_id: int, payload: ReplyIn,
               _: bool = Depends(require_owner), db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found.")
    message.reply = payload.reply.strip()
    db.commit()
    return {"ok": True, "notice": "Reply saved. The sender can read it using their private receipt link."}

@app.post("/api/messages/{message_id}/favorite")
def toggle_favorite(message_id: int, _: bool = Depends(require_owner),
                    db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found.")
    message.is_favorite = not message.is_favorite
    db.commit()
    return {"favorite": message.is_favorite}

@app.delete("/api/messages/{message_id}")
def delete_message(message_id: int, _: bool = Depends(require_owner),
                   db: Session = Depends(get_db)):
    message = db.get(Message, message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found.")
    db.delete(message)
    db.commit()
    return {"ok": True}
