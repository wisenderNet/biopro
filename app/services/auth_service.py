import threading
from datetime import datetime, timedelta, timezone
from typing import Optional
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session
from app.config import settings
from app.database import get_db
from app.models.user import User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

SESSION_COOKIE_NAME = "bio_session_token"

# Roles del panel:
#   admin      -> acceso total.
#   supervisor -> lectura y escritura en sus módulos permitidos.
#   user       -> (heredado de versiones anteriores) equivale a supervisor.
#   operator   -> solo lectura en sus módulos permitidos.
VALID_ROLES = ("admin", "supervisor", "operator", "user")
WRITE_ROLES = ("admin", "supervisor", "user")

VALID_MODULES = (
    "dashboard", "devices", "employees", "shifts", "raw_logs",
    "attendance", "reports", "holidays", "system", "settings",
)


def normalize_modules(raw: Optional[str], role: str) -> str:
    """Limpia la lista de módulos: solo módulos conocidos, sin duplicados. Admin siempre 'all'."""
    if role == "admin":
        return "all"
    items = []
    for m in (raw or "").split(","):
        m = m.strip().lower()
        if m == "all":
            return "all"
        if m in VALID_MODULES and m not in items:
            items.append(m)
    return ",".join(items) or "dashboard"


class LoginThrottle:
    """Bloqueo temporal tras varios intentos fallidos de inicio de sesión (por usuario e IP)."""
    _lock = threading.Lock()
    _attempts: dict[str, tuple[int, Optional[datetime]]] = {}

    @classmethod
    def _key(cls, username: str, ip: str) -> str:
        return f"{(username or '').strip().lower()}|{ip or '-'}"

    @classmethod
    def locked_until(cls, username: str, ip: str) -> Optional[datetime]:
        with cls._lock:
            count, until = cls._attempts.get(cls._key(username, ip), (0, None))
            if until and until > datetime.now(timezone.utc):
                return until
            return None

    @classmethod
    def register_failure(cls, username: str, ip: str) -> None:
        with cls._lock:
            key = cls._key(username, ip)
            count, until = cls._attempts.get(key, (0, None))
            if until and until <= datetime.now(timezone.utc):
                count = 0
            count += 1
            new_until = None
            if count >= settings.LOGIN_MAX_ATTEMPTS:
                new_until = datetime.now(timezone.utc) + timedelta(minutes=settings.LOGIN_LOCKOUT_MINUTES)
                count = 0
            cls._attempts[key] = (count, new_until)

    @classmethod
    def reset(cls, username: str, ip: str) -> None:
        with cls._lock:
            cls._attempts.pop(cls._key(username, ip), None)

    @classmethod
    def clear_all(cls) -> None:
        with cls._lock:
            cls._attempts.clear()


class AuthService:
    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        try:
            return pwd_context.verify(plain_password, hashed_password)
        except Exception:
            return False

    @staticmethod
    def get_password_hash(password: str) -> str:
        return pwd_context.hash(password)

    @staticmethod
    def validate_password_strength(password: str) -> None:
        if not password or len(password) < settings.PASSWORD_MIN_LENGTH:
            raise HTTPException(
                status_code=400,
                detail=f"La contraseña debe tener al menos {settings.PASSWORD_MIN_LENGTH} caracteres."
            )

    @staticmethod
    def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
        to_encode = data.copy()
        expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
        to_encode.update({"exp": expire})
        return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def get_current_user_dep(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """
    Obtiene el usuario autenticado desde la cabecera Authorization: Bearer (clientes API)
    o desde la cookie HttpOnly de sesión (navegador). Ya no se aceptan tokens en la URL
    (?token=...) porque quedan registrados en historiales y logs.
    """
    raw_token = token
    if not raw_token:
        raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        return None

    try:
        payload = jwt.decode(raw_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            return None
    except JWTError:
        return None

    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active:
        return None
    return user


def require_user_dep(current_user: Optional[User] = Depends(get_current_user_dep)) -> User:
    if not current_user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No autenticado o token expirado. Por favor inicia sesión.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return current_user


def _user_modules(user: User) -> list[str]:
    return [m.strip().lower() for m in (user.allowed_modules or "").split(",") if m.strip()]


def user_has_module(user: User, module_name: str) -> bool:
    if user.role == "admin":
        return True
    allowed = _user_modules(user)
    return "all" in allowed or module_name.lower() in allowed


def require_role_dep(allowed_roles: list[str]):
    def role_checker(current_user: User = Depends(require_user_dep)) -> User:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permisos insuficientes. Requiere roles: {allowed_roles}"
            )
        return current_user
    return role_checker


def require_module_dep(module_name: str):
    """Acceso de LECTURA a un módulo."""
    def module_checker(current_user: User = Depends(require_user_dep)) -> User:
        if user_has_module(current_user, module_name):
            return current_user
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Acceso denegado: tu cuenta no tiene permisos para el módulo '{module_name}'."
        )
    return module_checker


def require_module_write_dep(module_name: str):
    """Acceso de ESCRITURA a un módulo: requiere el módulo y un rol con permiso de escritura."""
    def checker(current_user: User = Depends(require_user_dep)) -> User:
        if not user_has_module(current_user, module_name):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Acceso denegado: tu cuenta no tiene permisos para el módulo '{module_name}'."
            )
        if current_user.role not in WRITE_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tu rol es de solo lectura (operador). Solicita a un administrador permisos de edición."
            )
        return current_user
    return checker


def require_module_or_role_dep(module_name: str, allowed_roles: list[str] = ["admin"]):
    """Compatibilidad: ahora equivale a permiso de ESCRITURA sobre el módulo."""
    return require_module_write_dep(module_name)


AuthService.get_current_user = staticmethod(get_current_user_dep)
AuthService.require_user = staticmethod(require_user_dep)
AuthService.require_role = staticmethod(require_role_dep)
AuthService.require_module = staticmethod(require_module_dep)
AuthService.require_module_write = staticmethod(require_module_write_dep)
AuthService.require_module_or_role = staticmethod(require_module_or_role_dep)
