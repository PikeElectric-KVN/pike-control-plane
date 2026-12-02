"""Who is performing a write.

`ActorContext` carries the acting user's id, name and email through the record
write pipeline so default-value tokens like ``{{current_user.email}}`` and user
auto-fill can resolve without each layer re-querying the users table.

It deliberately says nothing about *permissions* — whether read-only columns are
stripped from a write is a separate decision (`strip_readonly` on
`RecordService.create_record`). Historically `actor_id is None` doubled as
"system write, keep readonly columns"; separating the two lets workflows and
forms resolve the user without changing what they're allowed to write.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

ActorVia = Literal["user", "workflow", "system"]


@dataclass(frozen=True)
class ActorContext:
    id: str | None = None
    email: str | None = None
    full_name: str | None = None
    via: ActorVia = "user"

    @classmethod
    def system(cls) -> "ActorContext":
        return cls(via="system")

    @classmethod
    def from_user(cls, user: Any, *, via: ActorVia = "user") -> "ActorContext":
        if user is None:
            return cls.system()
        return cls(
            id=str(user.id) if getattr(user, "id", None) else None,
            email=getattr(user, "email", None),
            full_name=getattr(user, "full_name", None),
            via=via,
        )

    @property
    def display_name(self) -> str | None:
        """Full name, falling back to email — what a "User name" column should hold."""
        return (self.full_name or "").strip() or self.email

    @property
    def is_loaded(self) -> bool:
        """True when name/email are known (or there is no user at all)."""
        return self.id is None or bool(self.email or self.full_name)


async def load_actor(
    db: AsyncSession, user_id: str | None, *, via: ActorVia = "user",
) -> ActorContext:
    """Build an ActorContext for `user_id`, reading name/email from the users table.

    Returns a system actor for a missing id. An id that no longer exists still
    yields an actor carrying just the id — callers stamping `created_by` should
    not lose attribution because the user was since deleted.
    """
    if not user_id:
        return ActorContext(via="system" if via == "user" else via)
    from app.models.user import User
    user = await db.get(User, str(user_id))
    if user is None:
        return ActorContext(id=str(user_id), via=via)
    return ActorContext.from_user(user, via=via)
