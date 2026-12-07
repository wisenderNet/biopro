from fastapi import APIRouter, Depends, HTTPException, status, Response, Request
from sqlalchemy.orm import Session
from typing import List
from app.database import get_db
from app.models.user import User
from app.models.audit import AuditLog
from app.schemas.user import LoginRequest, Token, UserOut, UserCreate, UserUpdate
from app.services.auth_service import (
    AuthService, LoginThrottle, SESSION_COOKIE_NAME, VALID_ROLES, normalize_modules
)
from app.config import settings

router = APIRouter(prefix="/api/auth", tags=["Autenticación"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "-"


def _validate_role(role: str) -> str:
    role = (role or "").strip().lower()
    if role not in VALID_ROLES:
        raise HTTPException(
            status_code=422,
            detail=f"Rol no válido: '{role}'. Roles permitidos: admin, supervisor, operator."
        )
    return role


@router.post("/login", response_model=Token)
def login(req: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    locked = LoginThrottle.locked_until(req.username, ip)
    if locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos fallidos. Intenta nuevamente en {settings.LOGIN_LOCKOUT_MINUTES} minutos."
        )

    user = db.query(User).filter(User.username == req.username).first()
    if not user or not AuthService.verify_password(req.password, user.hashed_password):
        LoginThrottle.register_failure(req.username, ip)
        db.add(AuditLog(
            user_id=user.id if user else None,
            action="LOGIN_FAILED",
            entity="user",
            entity_id=str(user.id) if user else None,
            details=f"Intento fallido de inicio de sesión para '{req.username[:50]}'",
            ip_address=ip
        ))
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Usuario inactivo en el sistema")

    LoginThrottle.reset(req.username, ip)
    db.add(AuditLog(
        user_id=user.id,
        action="LOGIN",
        entity="user",
        entity_id=str(user.id),
        details=f"Inicio de sesión exitoso para '{user.username}'",
        ip_address=ip
    ))
    db.commit()

    token = AuthService.create_access_token(data={"sub": user.username, "role": user.role})

    # Cookie HttpOnly: el JavaScript del navegador no puede leerla (protección ante XSS).
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="strict",
        path="/"
    )

    return {"access_token": token, "token_type": "bearer", "user": user}


@router.get("/me", response_model=UserOut)
def get_current_user_profile(user: User = Depends(AuthService.require_user)):
    return user


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"message": "Sesión cerrada exitosamente"}


# =========================================================================
# GESTIÓN DE USUARIOS Y PERMISOS POR MÓDULO (SOLO ADMINISTRADOR)
# =========================================================================

@router.get("/users", response_model=List[UserOut])
def list_panel_users(db: Session = Depends(get_db), admin: User = Depends(AuthService.require_role(["admin"]))):
    return db.query(User).order_by(User.id.asc()).all()


@router.post("/users", response_model=UserOut)
def create_panel_user(data: UserCreate, db: Session = Depends(get_db), admin: User = Depends(AuthService.require_role(["admin"]))):
    clean_username = data.username.strip().lower()
    if not clean_username:
        raise HTTPException(status_code=400, detail="El nombre de usuario no puede estar vacío.")
    if db.query(User).filter(User.username == clean_username).first():
        raise HTTPException(status_code=400, detail=f"El nombre de usuario '{clean_username}' ya existe.")
    if data.email and db.query(User).filter(User.email == data.email.strip()).first():
        raise HTTPException(status_code=400, detail=f"El correo '{data.email}' ya está registrado.")

    AuthService.validate_password_strength(data.password)
    role = _validate_role(data.role)

    new_user = User(
        username=clean_username,
        email=data.email.strip() if data.email else None,
        hashed_password=AuthService.get_password_hash(data.password),
        full_name=data.full_name.strip(),
        role=role,
        allowed_modules=normalize_modules(data.allowed_modules, role),
        is_active=data.is_active
    )
    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    db.add(AuditLog(
        user_id=admin.id,
        action="CREATE_USER",
        entity="user",
        entity_id=str(new_user.id),
        details=f"Usuario de panel creado: '{new_user.username}' (Rol: {new_user.role}, Módulos: {new_user.allowed_modules})"
    ))
    db.commit()
    return new_user


@router.put("/users/{user_id}", response_model=UserOut)
def update_panel_user(user_id: int, data: UserUpdate, db: Session = Depends(get_db), admin: User = Depends(AuthService.require_role(["admin"]))):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")

    new_role = _validate_role(data.role) if data.role is not None else None

    if target_user.username == "admin" and new_role and new_role != "admin":
        raise HTTPException(status_code=400, detail="No se puede cambiar el rol del administrador principal 'admin'.")
    if target_user.username == "admin" and data.is_active is False:
        raise HTTPException(status_code=400, detail="No se puede desactivar la cuenta del administrador principal 'admin'.")
    if target_user.id == admin.id and new_role and new_role != "admin":
        raise HTTPException(status_code=400, detail="No puedes quitarte a ti mismo el rol de administrador.")

    if data.full_name is not None:
        target_user.full_name = data.full_name.strip()
    if data.email is not None:
        target_user.email = data.email.strip() if data.email else None
    if new_role is not None:
        target_user.role = new_role
    if data.allowed_modules is not None or new_role is not None:
        target_user.allowed_modules = normalize_modules(
            data.allowed_modules if data.allowed_modules is not None else target_user.allowed_modules,
            target_user.role
        )
    if data.is_active is not None:
        target_user.is_active = data.is_active
    if data.password:
        AuthService.validate_password_strength(data.password)
        target_user.hashed_password = AuthService.get_password_hash(data.password)

    db.add(AuditLog(
        user_id=admin.id,
        action="UPDATE_USER",
        entity="user",
        entity_id=str(target_user.id),
        details=f"Usuario '{target_user.username}' actualizado (Rol: {target_user.role}, Módulos: {target_user.allowed_modules})"
    ))
    db.commit()
    db.refresh(target_user)
    return target_user


@router.delete("/users/{user_id}")
def delete_panel_user(user_id: int, db: Session = Depends(get_db), admin: User = Depends(AuthService.require_role(["admin"]))):
    target_user = db.query(User).filter(User.id == user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Usuario no encontrado.")
    if target_user.id == admin.id:
        raise HTTPException(status_code=400, detail="No puedes desactivar tu propia cuenta activa.")
    if target_user.username == "admin":
        raise HTTPException(status_code=400, detail="No se puede desactivar al administrador principal.")

    target_user.is_active = False
    db.add(AuditLog(
        user_id=admin.id,
        action="DEACTIVATE_USER",
        entity="user",
        entity_id=str(target_user.id),
        details=f"Usuario del panel '{target_user.username}' desactivado."
    ))
    db.commit()
    return {"message": f"Usuario '{target_user.username}' desactivado exitosamente."}
