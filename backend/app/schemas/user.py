from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr, Field

#: Registration is the only path that sets a password, so this is the whole of
#: the policy. Eight is the floor, not a recommendation — the point is that
#: there was none at all: an empty string was accepted, hashed, and became an
#: account whose password nobody had to know.
MIN_PASSWORD_LENGTH = 8


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=MIN_PASSWORD_LENGTH)
    full_name: str


class UserUpdate(BaseModel):
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None
    is_active: Optional[bool] = None


class UserResponse(BaseModel):
    id: str
    email: str
    full_name: str
    is_active: bool
    is_super_admin: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
