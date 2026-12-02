from fastapi.security import OAuth2PasswordBearer

# OAuth2 password bearer scheme for FastAPI dependency injection
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
