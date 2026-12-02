"""Peer links — the read-only keys this environment issues to the one above.

Same shape as runtime keys (`runtime_service.py`): a random `pk_pl_…` token,
shown once, of which only the sha256 is stored. A key is bound to ONE target
environment name, and every peer call must also say which environment it is
(`X-Pike-Environment`), so a key copied into the wrong install is refused
rather than quietly serving it another environment's requests.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.models.promotion import PeerLink

logger = structlog.get_logger()

KEY_PREFIX = "pk_pl_"


def generate_key() -> tuple[str, str, str]:
    """(plain_key, key_hash, display_prefix)."""
    plain = f"{KEY_PREFIX}{secrets.token_hex(32)}"
    return plain, hash_key(plain), plain[:14] + "…"


def hash_key(plain: str) -> str:
    return hashlib.sha256(plain.encode()).hexdigest()


def normalize_env(name: str | None) -> str:
    return (name or "").strip()


def same_env(a: str | None, b: str | None) -> bool:
    return normalize_env(a).lower() == normalize_env(b).lower() and bool(normalize_env(a))


class PeerLinkService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list(self) -> list[PeerLink]:
        return list((await self.db.execute(
            select(PeerLink).order_by(PeerLink.revoked_at.is_not(None), PeerLink.target_env)
        )).scalars().all())

    async def active_targets(self) -> list[str]:
        return list((await self.db.execute(
            select(PeerLink.target_env).where(PeerLink.revoked_at.is_(None)).order_by(PeerLink.target_env)
        )).scalars().all())

    async def create(self, target_env: str, actor_id: str | None) -> tuple[PeerLink, str]:
        env = normalize_env(target_env)
        if not env or len(env) > 64:
            raise ValidationError("Name the environment this key is for, e.g. 'QA' (64 characters at most).")
        clash = (await self.db.execute(
            select(PeerLink.id).where(
                PeerLink.revoked_at.is_(None), func.lower(PeerLink.target_env) == env.lower(),
            )
        )).scalar_one_or_none()
        if clash:
            raise ConflictError(f"There is already a live key for '{env}'. Rotate or revoke it instead.")
        plain, key_hash, prefix = generate_key()
        link = PeerLink(target_env=env, key_hash=key_hash, key_prefix=prefix, created_by=actor_id)
        self.db.add(link)
        await self.db.flush()
        logger.info("peer_link_created", link_id=link.id, target_env=env, actor_id=actor_id)
        return link, plain

    async def _get_live(self, link_id: str) -> PeerLink:
        link = await self.db.get(PeerLink, link_id)
        if link is None or link.revoked_at is not None:
            raise NotFoundError("Key not found")
        return link

    async def rotate(self, link_id: str, actor_id: str | None) -> tuple[PeerLink, str]:
        link = await self._get_live(link_id)
        plain, link.key_hash, link.key_prefix = generate_key()
        await self.db.flush()
        logger.info("peer_link_rotated", link_id=link.id, target_env=link.target_env, actor_id=actor_id)
        return link, plain

    async def revoke(self, link_id: str, actor_id: str | None) -> None:
        link = await self._get_live(link_id)
        link.revoked_at = datetime.utcnow()
        await self.db.flush()
        logger.info("peer_link_revoked", link_id=link.id, target_env=link.target_env, actor_id=actor_id)

    async def authenticate(self, plain: str, environment: str | None) -> PeerLink | None:
        """The live link for `plain`, or None. Raises 403 when the key is real
        but the caller says it is a different environment than the key's."""
        if not plain or not plain.startswith(KEY_PREFIX):
            return None
        link = (await self.db.execute(
            select(PeerLink).where(PeerLink.key_hash == hash_key(plain), PeerLink.revoked_at.is_(None))
        )).scalar_one_or_none()
        if link is None:
            return None
        if not same_env(environment, link.target_env):
            raise ForbiddenError(
                f"This key was issued for the '{link.target_env}' environment, "
                f"but the caller says it is '{normalize_env(environment) or '(none)'}'."
            )
        link.last_used_at = datetime.utcnow()
        return link
