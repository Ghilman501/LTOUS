import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from sqlalchemy import update
from sqlalchemy.orm import Session

from auth import (
    GOOGLE_CLIENT_ID,
    create_access_token,
    get_current_user,
    hash_password,
    verify_google_token,
    verify_password,
)
from database import Base, engine, get_db
from models import User, Video, VideoStatus
from pipeline_service import run_ltous_pipeline
from telemetry import router as telemetry_router
from stabilize import router as stabilize_router
from analysis import router as analysis_router
from detection_api import router as detection_router
from pipeline_api import router as pipeline_router
from videos import router as videos_router

load_dotenv()

Base.metadata.create_all(bind=engine)

# Migration: add stabilized_path and stabilized_filename columns if missing
from sqlalchemy import text as sa_text
with engine.connect() as conn:
    for col_sql in [
        "ALTER TABLE videos ADD COLUMN stabilized_path VARCHAR(512)",
        "ALTER TABLE videos ADD COLUMN stabilized_filename VARCHAR(255)",
        "ALTER TABLE videos ADD COLUMN detected_path VARCHAR(512)",
        "ALTER TABLE videos ADD COLUMN detected_filename VARCHAR(255)",
    ]:
        try:
            conn.execute(sa_text(col_sql))
            conn.commit()
        except Exception:
            conn.rollback()

app = FastAPI(title="LTOUS Video Analytics API", version="1.1.0")

# Comma-separated CORS origins (e.g. "http://localhost:3000,http://localhost:5173")
raw_origins = os.getenv("FRONTEND_ORIGIN", "http://localhost:3000,http://localhost:5173")
ALLOWED_ORIGINS = [o.strip() for o in raw_origins.split(",") if o.strip()]

COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"
COOKIE_SAMESITE = os.getenv("COOKIE_SAMESITE", "lax").lower()
if COOKIE_SAMESITE not in {"lax", "strict", "none"}:
    COOKIE_SAMESITE = "lax"

UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR", "./uploads"))
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".webm", ".mkv"}
MAX_FREE_VIDEO_BYTES = int(os.getenv("MAX_FREE_VIDEO_MB", "50")) * 1024 * 1024
MAX_PRO_VIDEO_BYTES = int(os.getenv("MAX_PRO_VIDEO_MB", "500")) * 1024 * 1024

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(videos_router)
app.include_router(telemetry_router)
app.include_router(stabilize_router)
app.include_router(analysis_router)
app.include_router(detection_router)
app.include_router(pipeline_router)


class RegisterPayload(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None


class LoginPayload(BaseModel):
    email: EmailStr
    password: str


class GoogleAuthPayload(BaseModel):
    id_token: Optional[str] = None
    email: Optional[EmailStr] = None
    name: Optional[str] = None


def _set_auth_cookie(response: Response, token: str):
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        max_age=7 * 24 * 60 * 60,
    )


@app.post("/api/v1/auth/register")
def register(payload: RegisterPayload, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    existing = db.query(User).filter(User.email == email).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        email=email,
        name=(payload.name or email.split("@")[0]).strip(),
        password_hash=hash_password(payload.password),
        auth_provider="email",
        plan_type="free",
        videos_used=0,
        free_video_limit=5,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.email)
    _set_auth_cookie(response, token)
    return {"user": user.to_dict(), "access_token": token}


@app.post("/api/v1/auth/login")
def login(payload: LoginPayload, response: Response, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not user.password_hash or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(user.id, user.email)
    _set_auth_cookie(response, token)
    return {"user": user.to_dict(), "access_token": token}


@app.post("/api/v1/auth/google")
def google_auth(payload: GoogleAuthPayload, response: Response, db: Session = Depends(get_db)):
    """
    Verify Google ID token when provided (or required when GOOGLE_CLIENT_ID is configured).
    Resolve/create user by normalized email so Email and Google map to the same DB record.
    """
    if payload.id_token:
        verified = verify_google_token(payload.id_token)
        email = verified["email"]
        name = verified["name"]
    elif GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google id_token is required",
        )
    elif payload.email:
        # Local dev fallback only when GOOGLE_CLIENT_ID is unset and no id_token is sent
        email = payload.email.strip().lower()
        name = (payload.name or email.split("@")[0]).strip()
    else:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google credentials missing",
        )

    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            email=email,
            name=name,
            password_hash=None,
            auth_provider="google",
            plan_type="free",
            videos_used=0,
            free_video_limit=5,
        )
        db.add(user)
        db.commit()
        db.refresh(user)

    token = create_access_token(user.id, user.email)
    _set_auth_cookie(response, token)
    return {"user": user.to_dict(), "access_token": token}


@app.get("/api/v1/auth/me")
def me(current_user: User = Depends(get_current_user)):
    return {"user": current_user.to_dict()}


@app.post("/api/v1/auth/logout")
def logout(response: Response):
    response.delete_cookie(
        "access_token",
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
    )
    return {"status": "logged_out"}


@app.post("/api/v1/pipeline/process")
async def process_pipeline(
    file: Optional[UploadFile] = File(None),
    video_id: Optional[str] = Form(None),
    algorithm: str = Form("kalman"),
    strength: float = Form(0.8),
    confidence_threshold: float = Form(0.7),
    iou_threshold: float = Form(0.5),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Validate uploaded video & parameters, enforce 5-video Free Trial quota,
    atomically increment videos_used after validation succeeds, and run LTOUS pipeline.
    """
    # 1. Pre-check quota before saving/processing
    if current_user.plan_type != "pro" and current_user.videos_used >= current_user.free_video_limit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "FREE_LIMIT_REACHED",
                "message": "Free trial limit of 5 videos reached. Upgrade to Pro for unlimited processing.",
                "videos_used": current_user.videos_used,
                "free_video_limit": current_user.free_video_limit,
            },
        )

    # 2. Validate uploaded file extension & size before incrementing quota
    saved_path: Optional[Path] = None
    if file is not None:
        ext = Path(file.filename or "").suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported video format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}",
            )

        max_bytes = MAX_PRO_VIDEO_BYTES if current_user.plan_type == "pro" else MAX_FREE_VIDEO_BYTES
        unique_name = f"{current_user.id}_{uuid.uuid4().hex}{ext}"
        saved_path = UPLOAD_DIR / unique_name

        total_bytes = 0
        try:
            with saved_path.open("wb") as buffer:
                while chunk := await file.read(1024 * 1024):
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail=f"Video exceeds max size ({max_bytes // (1024 * 1024)} MB) for your {current_user.plan_type} plan.",
                        )
                    buffer.write(chunk)
        except HTTPException:
            if saved_path.exists():
                saved_path.unlink(missing_ok=True)
            raise
        except Exception:
            if saved_path.exists():
                saved_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail="Failed to store uploaded video")

    # 3. Atomically increment videos_used for free users only after validation succeeds
    if current_user.plan_type != "pro":
        stmt = (
            update(User)
            .where(
                User.id == current_user.id,
                User.plan_type == "free",
                User.videos_used < User.free_video_limit,
            )
            .values(videos_used=User.videos_used + 1)
        )
        result = db.execute(stmt)
        db.commit()

        if result.rowcount == 0:
            if saved_path and saved_path.exists():
                saved_path.unlink(missing_ok=True)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FREE_LIMIT_REACHED",
                    "message": "Free trial limit of 5 videos reached. Upgrade to Pro for unlimited processing.",
                    "videos_used": current_user.videos_used,
                    "free_video_limit": current_user.free_video_limit,
                },
            )
        db.refresh(current_user)

    # Save video metadata to videos table (so it appears in StreamManager)
    pipeline_video_id = video_id
    if saved_path is not None and file is not None:
        pipeline_video_id = uuid.uuid4().hex
        video_record = Video(
            video_id=pipeline_video_id,
            user_id=current_user.id,
            filename=file.filename or saved_path.name,
            file_path=str(saved_path),
            file_size=total_bytes,
            mime_type=file.content_type or "video/mp4",
            status=VideoStatus.uploaded,
        )
        db.add(video_record)
        db.commit()
        db.refresh(video_record)

    # 4. Run LTOUS pipeline (OpenCV stabilization + YOLOv8 + BoT-SORT)
    pipeline_result = run_ltous_pipeline(
        video_path=saved_path,
        algorithm=algorithm,
        strength=strength,
        confidence_threshold=confidence_threshold,
        iou_threshold=iou_threshold,
        user_id=current_user.id,
        video_id=pipeline_video_id,
    )

    # Update video status to completed after pipeline runs
    if pipeline_video_id:
        video_record = (
            db.query(Video)
            .filter(Video.video_id == pipeline_video_id, Video.user_id == current_user.id)
            .first()
        )
        if video_record:
            video_record.status = VideoStatus.completed
            db.commit()

    return {
        "status": "processing_started",
        "video_id": pipeline_video_id or (saved_path.stem if saved_path else None),
        "pipeline_result": pipeline_result,
        "user": current_user.to_dict(),
    }


@app.post("/api/v1/billing/upgrade-pro")
def upgrade_to_pro(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    current_user.plan_type = "pro"
    current_user.pro_activated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(current_user)
    return {
        "status": "upgraded",
        "user": current_user.to_dict(),
    }
