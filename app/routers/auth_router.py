from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from app.auth import create_token, get_current_user, verify_password
from app.database import db_session

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(req: LoginRequest):
    with db_session() as conn:
        user = conn.execute(
            "SELECT id, username, password_hash, full_name, role, phone, is_active FROM users WHERE username = ?",
            (req.username.strip(),),
        ).fetchone()
    if not user or not user["is_active"] or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    user_dict = {
        "id": user["id"],
        "username": user["username"],
        "full_name": user["full_name"],
        "role": user["role"],
        "phone": user["phone"],
    }
    token = create_token(user_dict)
    return {"access_token": token, "token_type": "bearer", "user": user_dict}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    return {"user": user}


@router.get("/demo-users")
def demo_users():
    """Returns non-sensitive demo usernames and roles for quick login testing."""
    with db_session() as conn:
        rows = conn.execute(
            "SELECT username, full_name, role FROM users WHERE is_active = 1 ORDER BY id"
        ).fetchall()
    return {"users": [dict(r) for r in rows], "default_password": "pass123"}
