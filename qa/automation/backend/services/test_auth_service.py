import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, UnauthorizedError
from app.schemas.user import UserCreate
from app.services.auth_service import AuthService, hash_password, verify_password



class TestHashPassword:
    def test_hash_password_returns_string(self):
        hashed = hash_password("mypassword")
        assert isinstance(hashed, str)
        assert hashed != "mypassword"

    def test_verify_password_correct(self):
        hashed = hash_password("mypassword")
        assert verify_password("mypassword", hashed) is True

    def test_verify_password_incorrect(self):
        hashed = hash_password("mypassword")
        assert verify_password("wrongpassword", hashed) is False


@pytest.mark.asyncio
class TestAuthService:
    async def test_register_user_success(self, db_session: AsyncSession):
        service = AuthService(db_session)
        data = UserCreate(
            email="newuser@example.com",
            password="securepassword",
            full_name="New User",
        )
        user = await service.register_user(data)

        assert user.email == "newuser@example.com"
        assert user.full_name == "New User"
        assert user.hashed_password != "securepassword"
        assert user.is_active is True

    async def test_register_user_duplicate_email(self, db_session: AsyncSession):
        service = AuthService(db_session)
        data = UserCreate(
            email="duplicate@example.com",
            password="password123",
            full_name="Dup User",
        )
        await service.register_user(data)

        with pytest.raises(ConflictError, match="already exists"):
            await service.register_user(data)

    async def test_login_user_success(self, db_session: AsyncSession):
        service = AuthService(db_session)
        data = UserCreate(
            email="loginuser@example.com",
            password="mypassword",
            full_name="Login User",
        )
        await service.register_user(data)

        token_response = await service.login_user("loginuser@example.com", "mypassword")
        assert token_response.access_token
        assert token_response.token_type == "bearer"

    async def test_login_user_wrong_password(self, db_session: AsyncSession):
        service = AuthService(db_session)
        data = UserCreate(
            email="wrongpass@example.com",
            password="correctpassword",
            full_name="Wrong Pass",
        )
        await service.register_user(data)

        with pytest.raises(UnauthorizedError):
            await service.login_user("wrongpass@example.com", "wrongpassword")

    async def test_login_user_nonexistent_email(self, db_session: AsyncSession):
        service = AuthService(db_session)

        with pytest.raises(UnauthorizedError):
            await service.login_user("nonexistent@example.com", "password")
