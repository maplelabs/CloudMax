import logging
import os
import secrets
from datetime import datetime, timedelta
from typing import Optional, Dict, Any

import jwt
from passlib.context import CryptContext

logger = logging.getLogger(__name__)

# JWT Configuration
#
# JWT_SECRET_KEY should be set explicitly (and persisted) in any deployment
# that needs sessions to survive a process restart, or that runs more than
# one backend process/replica. If it isn't set, we fall back to a random,
# process-local secret -- this is fine for a single-process local/dev run,
# but it means:
#   - every restart of this process invalidates all existing access/refresh
#     tokens (users get logged out, see "Invalid or expired token")
#   - multiple replicas or worker processes would each mint a different
#     secret, so a token issued by one would fail verification on another
_env_jwt_secret = os.getenv("JWT_SECRET_KEY")
if _env_jwt_secret:
    JWT_SECRET_KEY = _env_jwt_secret
else:
    JWT_SECRET_KEY = os.environ.setdefault("JWT_SECRET_KEY", secrets.token_urlsafe(32))
    logger.warning(
        "[AUTH] JWT_SECRET_KEY is not set -- generated a random, process-local "
        "secret for this run. All existing sessions will be invalidated on the "
        "next restart, and this will break token validation if you run more "
        "than one backend process/replica. Set JWT_SECRET_KEY explicitly "
        "(and keep it persisted) for any deployment beyond local/dev use."
    )
JWT_ALGORITHM = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))

# Password hashing
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    """Hash plain password using bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify plain password against stored hash."""
    return pwd_context.verify(plain_password, hashed_password)


def hash_token(token: str) -> str:
    """Hash refresh token before storing in DB."""
    return pwd_context.hash(token)


def verify_token(plain_token: str, hashed_token: str) -> bool:
    """Verify a provided refresh token against its stored hash."""
    return pwd_context.verify(plain_token, hashed_token)


# Token creation
def create_access_token(data: Dict[str, Any]) -> str:
    """
    Create a short-lived JWT access token with the minimum claims required by the app.
    """
    minimal = {
        "sub": data.get("sub"),
        "admin": bool(data.get("admin", False)),
    }
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    minimal.update({
        "exp": expire,
        "iat": datetime.utcnow(),
        "type": "access"
    })
    return jwt.encode(minimal, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)


import uuid


def create_refresh_token(data: Dict[str, Any]) -> tuple[str, datetime]:
    """
    Create a long-lived JWT refresh token with unique ID and expiry.
    Returns (token, expires_at)
    """
    minimal = {
        "sub": data.get("sub"),
        "admin": bool(data.get("admin", False)),
    }
    expire = datetime.utcnow() + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    minimal.update({
        "exp": expire,
        "iat": datetime.utcnow(),
        "jti": str(uuid.uuid4()),
        "type": "refresh"
    })
    token = jwt.encode(minimal, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
    return token, expire


# Token decoding

def decode_token(token: str) -> Optional[Dict[str, Any]]:
    """
    Decode a JWT token and return its payload if valid,
    otherwise return None.
    """
    try:
        return jwt.decode(token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None
