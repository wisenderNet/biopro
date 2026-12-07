import pytest
from app.services.auth_service import AuthService

def test_password_hashing():
    pwd = "secretpassword123"
    hashed = AuthService.get_password_hash(pwd)
    assert hashed != pwd
    assert AuthService.verify_password(pwd, hashed)
    assert not AuthService.verify_password("wrongpassword", hashed)

def test_jwt_token_generation():
    data = {"sub": "admin", "role": "admin"}
    token = AuthService.create_access_token(data)
    assert isinstance(token, str)
    assert len(token) > 20
