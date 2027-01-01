import uuid
import sqlite3
from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/api/v1/billing", tags=["billing"])
DB_PATH = Path(__file__).resolve().parent / "LTOUS.db"


class MockCheckoutRequest(BaseModel):
    plan: str = "pro"
    card_last4: str = "4242"
    payment_method: str = "demo_card"  # demo_card | jazzcash_demo | easypaisa_demo
    amount: float = 29.0
    currency: str = "USD"


def _ensure_payments_table(conn: sqlite3.Connection):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            txn_ref TEXT UNIQUE NOT NULL,
            plan_type TEXT NOT NULL,
            amount REAL NOT NULL,
            currency TEXT NOT NULL,
            payment_method TEXT NOT NULL,
            card_last4 TEXT,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


@router.post("/checkout-demo")
def checkout_demo(
    body: MockCheckoutRequest,
    current_user=Depends(get_current_user),
):
    if body.plan != "pro":
        raise HTTPException(status_code=400, detail="Unsupported plan")

    txn_ref = f"LTOUS-{uuid.uuid4().hex[:10].upper()}"
    now = datetime.utcnow().isoformat()

    conn = sqlite3.connect(DB_PATH)
    try:
        _ensure_payments_table(conn)
        conn.execute(
            """
            INSERT INTO payments
            (user_id, txn_ref, plan_type, amount, currency, payment_method, card_last4, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                current_user.id,
                txn_ref,
                "pro",
                body.amount,
                body.currency,
                body.payment_method,
                (body.card_last4 or "4242")[-4:],
                "succeeded",
                now,
            ),
        )
        conn.execute(
            "UPDATE users SET plan_type = 'pro', videos_used = 0 WHERE id = ?",
            (current_user.id,),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "status": "succeeded",
        "txn_ref": txn_ref,
        "plan_type": "pro",
        "amount": body.amount,
        "currency": body.currency,
        "created_at": now,
    }


@router.get("/history")
def billing_history(current_user=Depends(get_current_user)):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        _ensure_payments_table(conn)
        rows = conn.execute(
            "SELECT txn_ref, plan_type, amount, currency, payment_method, card_last4, status, created_at "
            "FROM payments WHERE user_id = ? ORDER BY id DESC LIMIT 20",
            (current_user.id,),
        ).fetchall()
        return {"payments": [dict(r) for r in rows]}
    finally:
        conn.close()