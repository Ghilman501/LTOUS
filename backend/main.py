import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Response, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from sqlalchemy import text as sa_text
from sqlalchemy import update
from sqlalchemy.orm import Session

from analysis import router as analysis_router
from auth import (
    GOOGLE_CLIENT_ID,
    create_access_token,
    get_current_user,
    hash_password,
    verify_google_token,
    verify_password,
)
from database import Base, engine, get_db
from detection_api import router as detection_router
from models import User, Video, VideoStatus
from pipeline_api import router as pipeline_router
from pipeline_service import run_ltous_pipeline
from stabilize import router as stabilize_router
from telemetry import router as telemetry_router
from videos import router as videos_router

load_dotenv()

Base.metadata.create_all(bind=engine)

# Migration: add stabilized/detected columns if missing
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
    algorithm: str = Form("blue_guard_tracking"),
    strength: float = Form(0.8),
    confidence_threshold: float = Form(0.25),
    iou_threshold: float = Form(0.5),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Runs the real LTOUS combined pipeline (Blue Guard Stabilization -> YOLOv8 -> BoT-SORT).
    Accepts either a newly uploaded `file` or an existing `video_id`.
    Free-tier quota is incremented only for new file uploads (existing videos were already counted).
    """
    saved_path: Optional[Path] = None
    existing_video: Optional[Video] = None
    total_bytes = 0

    if file is not None:
        if current_user.plan_type != "pro" and current_user.videos_used >= current_user.free_video_limit:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "FREE_LIMIT_REACHED",
                    "message": f"Free trial limit of {current_user.free_video_limit} videos reached. Upgrade to Pro for unlimited processing.",
                    "videos_used": current_user.videos_used,
                    "free_video_limit": current_user.free_video_limit,
                },
            )

        ext = Path(file.filename or "").suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported video format '{ext}'. Allowed: {', '.join(sorted(ALLOWED_VIDEO_EXTENSIONS))}",
            )

        max_bytes = MAX_PRO_VIDEO_BYTES if current_user.plan_type == "pro" else MAX_FREE_VIDEO_BYTES
        unique_name = f"{current_user.id}_{uuid.uuid4().hex}{ext}"
        saved_path = UPLOAD_DIR / unique_name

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
            saved_path.unlink(missing_ok=True)
            raise
        except Exception:
            saved_path.unlink(missing_ok=True)
            raise HTTPException(status_code=500, detail="Failed to store uploaded video")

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
                saved_path.unlink(missing_ok=True)
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={
                        "code": "FREE_LIMIT_REACHED",
                        "message": f"Free trial limit of {current_user.free_video_limit} videos reached. Upgrade to Pro for unlimited processing.",
                        "videos_used": current_user.videos_used,
                        "free_video_limit": current_user.free_video_limit,
                    },
                )
            db.refresh(current_user)

        pipeline_video_id = uuid.uuid4().hex
        video_record = Video(
            video_id=pipeline_video_id,
            user_id=current_user.id,
            filename=file.filename or saved_path.name,
            file_path=str(saved_path),
            file_size=total_bytes,
            mime_type=file.content_type or "video/mp4",
            status=VideoStatus.processing,
        )
        db.add(video_record)
        db.commit()
        db.refresh(video_record)
    elif video_id:
        existing_video = (
            db.query(Video)
            .filter(Video.video_id == video_id, Video.user_id == current_user.id)
            .first()
        )
        if not existing_video:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video not found")
        saved_path = Path(existing_video.file_path)
        if not saved_path.is_file():
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video file not found on server")
        pipeline_video_id = existing_video.video_id
        video_record = existing_video
        video_record.status = VideoStatus.processing
        db.commit()
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either a video file or an existing video_id",
        )

    try:
        pipeline_result = run_ltous_pipeline(
            video_path=saved_path,
            algorithm=algorithm,
            strength=strength,
            confidence_threshold=confidence_threshold,
            iou_threshold=iou_threshold,
            user_id=current_user.id,
            video_id=pipeline_video_id,
        )
    except Exception as exc:
        video_record.status = VideoStatus.failed
        db.commit()
        raise HTTPException(status_code=500, detail=f"Pipeline failed: {exc}")

    if pipeline_result.get("ok") or pipeline_result.get("status") == "completed":
        out_path = pipeline_result.get("output_path")
        out_filename = pipeline_result.get("output_filename")
        if out_path and out_filename:
            video_record.stabilized_path = out_path
            video_record.stabilized_filename = out_filename
            video_record.detected_path = out_path
            video_record.detected_filename = out_filename
        video_record.status = VideoStatus.completed
        db.commit()
    else:
        video_record.status = VideoStatus.failed
        db.commit()
        raise HTTPException(
            status_code=500,
            detail=pipeline_result.get("error") or "Pipeline failed",
        )

    return {
        "status": "completed",
        "video_id": pipeline_video_id,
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


from typing import Optional
import uuid
from pydantic import BaseModel
from sqlalchemy import Column, Integer, String, Float, DateTime
from database import Base


class BillingPayment(Base):
    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=False)
    txn_ref = Column(String(64), unique=True, index=True, nullable=False)
    plan_type = Column(String(20), nullable=False, default="pro")
    amount = Column(Float, nullable=False, default=29.0)
    currency = Column(String(10), nullable=False, default="USD")
    payment_method = Column(String(32), nullable=False, default="demo_card")
    card_last4 = Column(String(4), nullable=True)
    status = Column(String(20), nullable=False, default="succeeded")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)


class DemoCheckoutRequest(BaseModel):
    plan: str = "pro"
    payment_method: str = "demo_card"  # demo_card | jazzcash_demo | easypaisa_demo
    card_last4: Optional[str] = "4242"
    amount: float = 29.0
    currency: str = "USD"


@app.on_event("startup")
def _ensure_billing_tables():
    Base.metadata.create_all(bind=engine)


@app.post("/api/v1/billing/checkout-demo")
def billing_checkout_demo(
    body: DemoCheckoutRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if body.plan != "pro":
        raise HTTPException(status_code=400, detail="Unsupported plan")

    Base.metadata.create_all(bind=engine)
    now = datetime.now(timezone.utc)
    txn_ref = f"LTOUS-{uuid.uuid4().hex[:10].upper()}"
    last4 = (body.card_last4 or "4242")[-4:]

    payment = BillingPayment(
        user_id=current_user.id,
        txn_ref=txn_ref,
        plan_type="pro",
        amount=body.amount,
        currency=body.currency,
        payment_method=body.payment_method,
        card_last4=last4,
        status="succeeded",
        created_at=now,
    )
    db.add(payment)

    current_user.plan_type = "pro"
    current_user.pro_activated_at = now
    db.commit()
    db.refresh(current_user)

    return {
        "status": "succeeded",
        "txn_ref": txn_ref,
        "plan_type": "pro",
        "amount": body.amount,
        "currency": body.currency,
        "payment_method": body.payment_method,
        "card_last4": last4,
        "created_at": now.isoformat(),
        "user": current_user.to_dict(),
    }


@app.get("/api/v1/billing/history")
def billing_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    Base.metadata.create_all(bind=engine)
    rows = (
        db.query(BillingPayment)
        .filter(BillingPayment.user_id == current_user.id)
        .order_by(BillingPayment.id.desc())
        .limit(20)
        .all()
    )
    return {
        "payments": [
            {
                "txn_ref": r.txn_ref,
                "plan_type": r.plan_type,
                "amount": r.amount,
                "currency": r.currency,
                "payment_method": r.payment_method,
                "card_last4": r.card_last4,
                "status": r.status,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }
