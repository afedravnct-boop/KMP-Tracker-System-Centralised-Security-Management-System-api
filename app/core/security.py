import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
import jwt
from jwt.exceptions import PyJWTError as JWTError
from passlib.context import CryptContext

# Security Constants (set SECRET_KEY in Render / UPF ICT Environment Variables for production)
SECRET_KEY = os.getenv("SECRET_KEY", "your-super-secret-kmp-tracker-key").strip()
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))

# Password Hashing Configuration
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def _truncate_bcrypt_bytes(password: str) -> bytes:
    """Safely enforces bcrypt's 72-byte UTF-8 limit without breaking ASCII hashes."""
    return str(password or "").encode("utf-8")[:72]


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        return pwd_context.verify(_truncate_bcrypt_bytes(plain_password), hashed_password)
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    """Generates a secure bcrypt hash for a new password."""
    return pwd_context.hash(_truncate_bcrypt_bytes(password))


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """Generates the signed JWT token for React."""
    to_encode = data.copy()
    now_utc = datetime.now(timezone.utc)
    expire = now_utc + (
        expires_delta if expires_delta else timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"iat": now_utc, "exp": expire})
    token = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return token.decode("utf-8") if isinstance(token, bytes) else token


def decode_access_token(token: str) -> dict[str, Any]:
    """Decodes and validates a JWT using PyJWT."""
    return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
