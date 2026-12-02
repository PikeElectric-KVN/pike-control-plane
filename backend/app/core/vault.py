"""Azure Key Vault secret loader.

Fetches secrets at application startup and injects them into the settings singleton.
Uses DefaultAzureCredential — works with `az login` locally and Managed Identity
on Azure Container Apps in production. Only runs when AZURE_KEYVAULT_URL is set.
"""
from __future__ import annotations

import asyncio

from app.core.logger import get_logger

logger = get_logger(__name__)

# Maps Key Vault secret name → settings attribute name
_SECRET_MAP = {
    "microsoft-client-secret": "MICROSOFT_CLIENT_SECRET",
}


async def load_secrets(settings) -> None:
    if not settings.AZURE_KEYVAULT_URL:
        return

    vault_url = settings.AZURE_KEYVAULT_URL

    def _fetch() -> dict[str, str]:
        from azure.identity import DefaultAzureCredential
        from azure.keyvault.secrets import SecretClient

        cred = DefaultAzureCredential()
        client = SecretClient(vault_url=vault_url, credential=cred)
        return {
            attr: client.get_secret(kv_name).value
            for kv_name, attr in _SECRET_MAP.items()
        }

    try:
        fetched = await asyncio.to_thread(_fetch)
        for attr, value in fetched.items():
            if value:
                setattr(settings, attr, value)
        logger.info("vault: secrets loaded", count=len(fetched), vault=vault_url)
    except Exception as exc:
        logger.error("vault: failed to load secrets", error=str(exc), vault=vault_url)
        raise RuntimeError(f"Could not load secrets from Key Vault ({vault_url}): {exc}") from exc
