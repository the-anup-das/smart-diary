from fastapi import APIRouter, Depends, Header, HTTPException, status, Response, Cookie
from sqlalchemy.orm import Session
import bcrypt
import hashlib
import smtplib
from email.message import EmailMessage
from jose import jwt, JWTError
from datetime import datetime, timedelta
from pydantic import BaseModel
from database import get_db
from rate_limit import rate_limit
from server_settings import jwt_secret
import models
import server_settings
import os

router = APIRouter()
SECRET_KEY = jwt_secret()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_DAYS = 7
RESET_TOKEN_EXPIRE_MINUTES = 30

class UserCreate(BaseModel):
    email: str
    password: str
    name: str

class UserLogin(BaseModel):
    email: str
    password: str

class ForgotPassword(BaseModel):
    email: str

class ResetPassword(BaseModel):
    token: str
    new_password: str

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(days=ACCESS_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def _start_session(response: Response, user: models.User):
    token = create_access_token(data={"userId": user.id, "se": user.session_epoch})
    response.set_cookie(key="session", value=token, httponly=True, max_age=604800, samesite="lax", path="/")

def _clear_session(response: Response):
    response.delete_cookie(key="session", httponly=True, samesite="lax", path="/")

def verify_session(session: str = Cookie(None), x_diary_user: str | None = Header(None), db: Session = Depends(get_db)) -> str:
    """Whose request this is. The cookie is the browser's, so a page that was opened for one person can send the session of
    somebody who signed in later. A page can therefore say whose it is, and is refused then. Older pages do not say."""
    if not session:
        raise HTTPException(status_code=401, detail="Unauthorized")
    try:
        payload = jwt.decode(session, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="Unauthorized")
    user_id = payload.get("userId")
    # Single-purpose tokens (e.g. password reset) are signed with the same
    # key but must never be accepted as a login session.
    if user_id is None or payload.get("purpose") is not None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    # Only this column, on every request: preferences can be large.
    epoch = db.query(models.User.session_epoch).filter(models.User.id == user_id).scalar()
    # The account is gone, or its sessions were ended. Sessions from before accounts had an epoch count as 0.
    if epoch is None or payload.get("se", 0) != epoch:
        raise HTTPException(status_code=401, detail="Unauthorized")
    if x_diary_user is not None and x_diary_user != user_id:
        raise HTTPException(status_code=401, detail="Someone else is signed in.")
    return user_id

def _password_fingerprint(hashed_password: str) -> str:
    # Bound to the current hash so a reset token becomes single-use:
    # once the password changes, the fingerprint no longer matches.
    return hashlib.sha256(hashed_password.encode("utf-8")).hexdigest()[:16]


def _send_reset_link(email: str, reset_url: str):
    """Email the reset link if SMTP is configured; otherwise log it.

    Self-hosted deployments often have no mail server — printing the link to
    the backend logs lets the operator recover an account without one.
    """
    smtp_host = os.getenv("SMTP_HOST")
    if not smtp_host:
        print(f"[password-reset] SMTP not configured. Reset link for {email}: {reset_url}")
        return

    msg = EmailMessage()
    msg["Subject"] = "Reset your Notebook password"
    msg["From"] = os.getenv("SMTP_FROM", "notebook@localhost")
    msg["To"] = email
    msg.set_content(
        "A password reset was requested for your Notebook journal.\n\n"
        f"Reset it here (valid for {RESET_TOKEN_EXPIRE_MINUTES} minutes): {reset_url}\n\n"
        "If you didn't request this, you can safely ignore this email."
    )
    port = int(os.getenv("SMTP_PORT", "587"))
    with smtplib.SMTP(smtp_host, port) as server:
        server.starttls()
        smtp_user = os.getenv("SMTP_USER")
        if smtp_user:
            server.login(smtp_user, os.getenv("SMTP_PASSWORD", ""))
        server.send_message(msg)


def _account_for(db: Session, address: str) -> models.User | None:
    """The account with this address as typed. Failing that, the only one it matches without regard to case and outer
    spaces: signing up with another spelling is refused, so the person could not get in otherwise."""
    from ownership import same_address  # here, because ownership imports this module

    exact = db.query(models.User).filter(models.User.email == address).first()
    if exact:
        return exact
    matches = [id for id, email in db.query(models.User.id, models.User.email) if same_address(email, address)]
    return db.query(models.User).filter(models.User.id == matches[0]).first() if len(matches) == 1 else None


def _has_accounts(db: Session) -> bool:
    return db.query(models.User.id).first() is not None


@router.get("/api/auth/options")
def auth_options(db: Session = Depends(get_db)):
    """What the sign-in page needs to know before anybody has signed in."""
    return {"registration_open": server_settings.current().allow_registration or not _has_accounts(db)}

@router.post("/api/auth/register", status_code=status.HTTP_201_CREATED, dependencies=[Depends(rate_limit("register", 5, 3600))])
def register(user: UserCreate, response: Response, db: Session = Depends(get_db)):
    # Here, because ownership imports this module.
    from ownership import MEMBER, OWNER, address_in_use, is_owner_email, lock_owner_choice, may_sign_up_first

    # Before the lock, because it takes a while and nobody else can sign up meanwhile.
    hashed_password = bcrypt.hashpw(user.password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

    lock_owner_choice(db)  # two people signing up at once cannot both be the first
    is_first = not _has_accounts(db)
    if is_first and not may_sign_up_first(user.email):
        raise HTTPException(
            status_code=403, detail="The owner signs up first on this Notebook, with the address set in OWNER_EMAIL.")
    # Before the address is looked up, so that the answer does not say whether it has an account.
    if not is_first and not server_settings.current().allow_registration:
        raise HTTPException(status_code=403, detail="Sign-up is closed on this Notebook.")
    if address_in_use(db, user.email):
        raise HTTPException(status_code=409, detail="User already exists")
    if not is_first and is_owner_email(user.email):
        raise HTTPException(status_code=409, detail="This address is reserved. Create the account first, then set OWNER_EMAIL.")
    new_user = models.User(email=user.email, password=hashed_password, name=user.name, role=OWNER if is_first else MEMBER)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    
    _start_session(response, new_user)
    return {"success": True, "userId": new_user.id}

@router.post("/api/auth/login", status_code=status.HTTP_200_OK, dependencies=[Depends(rate_limit("login", 10, 300))])
def login(user: UserLogin, response: Response, db: Session = Depends(get_db)):
    db_user = _account_for(db, user.email)
    is_valid = False
    if db_user:
        try:
            is_valid = bcrypt.checkpw(user.password.encode('utf-8'), db_user.password.encode('utf-8'))
        except Exception:
            is_valid = False
            
    if not is_valid:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    _start_session(response, db_user)
    return {"success": True, "userId": db_user.id}

@router.post("/api/auth/logout")
def logout(response: Response):
    """Signs this browser out. It needs no valid session, so that one that has ended can be cleared too."""
    _clear_session(response)
    return {"success": True}

@router.post("/api/auth/logout-all")
def logout_all(response: Response, user_id: str = Depends(verify_session), db: Session = Depends(get_db)):
    """Ends every session of this account, on this browser as well."""
    db.query(models.User).filter(models.User.id == user_id).update({"session_epoch": models.User.session_epoch + 1})
    db.commit()
    _clear_session(response)
    return {"success": True}

@router.post("/api/auth/forgot-password", status_code=status.HTTP_200_OK, dependencies=[Depends(rate_limit("forgot", 3, 900))])
def forgot_password(payload: ForgotPassword, db: Session = Depends(get_db)):
    db_user = _account_for(db, payload.email)
    if db_user:
        reset_token = jwt.encode(
            {
                "userId": db_user.id,
                "purpose": "pwreset",
                "pwfp": _password_fingerprint(db_user.password),
                "exp": datetime.utcnow() + timedelta(minutes=RESET_TOKEN_EXPIRE_MINUTES),
            },
            SECRET_KEY,
            algorithm=ALGORITHM,
        )
        app_url = os.getenv("APP_URL", "http://localhost:3000").rstrip("/")
        try:
            # To the account's own address: the one that was typed can be somebody else's mailbox.
            _send_reset_link(db_user.email, f"{app_url}/reset-password?token={reset_token}")
        except Exception as e:
            print(f"[password-reset] Failed to deliver reset email: {e}")
    # Identical response whether or not the account exists — don't leak membership
    return {"success": True, "message": "If that account exists, a reset link has been sent."}

@router.post("/api/auth/reset-password", status_code=status.HTTP_200_OK, dependencies=[Depends(rate_limit("reset", 5, 900))])
def reset_password(payload: ResetPassword, db: Session = Depends(get_db)):
    if len(payload.new_password) < 5 or len(payload.new_password) > 71:
        raise HTTPException(status_code=422, detail="Password must be between 5 and 71 characters.")
    try:
        data = jwt.decode(payload.token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=400, detail="Reset link is invalid or has expired.")
    if data.get("purpose") != "pwreset":
        raise HTTPException(status_code=400, detail="Reset link is invalid or has expired.")

    db_user = db.query(models.User).filter(models.User.id == data.get("userId")).first()
    # Fingerprint mismatch means the password already changed since the token was
    # issued (token is single-use) — treat it the same as an expired link.
    if not db_user or data.get("pwfp") != _password_fingerprint(db_user.password):
        raise HTTPException(status_code=400, detail="Reset link is invalid or has expired.")

    salt = bcrypt.gensalt()
    db_user.password = bcrypt.hashpw(payload.new_password.encode("utf-8"), salt).decode("utf-8")
    db_user.session_epoch = models.User.session_epoch + 1  # whoever knew the old password is signed out
    db.commit()
    return {"success": True, "message": "Password updated. You can now log in."}
