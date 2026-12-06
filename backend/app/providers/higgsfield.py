"""Higgsfield adapter (AI video generation for UGC / cinematic scenes).

Status: configuration only. The key is read server-side from HIGGSFIELD_API_KEY and is never
sent to the browser. Generation calls are NOT wired yet because the public API endpoints and
pricing have not been verified against Higgsfield's official documentation. Until they are,
every generation method raises ProviderNotReady instead of returning invented results.
Founder Edit does not use this provider.
"""
from __future__ import annotations

from .. import config
from .base import Provider, ProviderNotReady

NOT_WIRED = ("Higgsfield generation is not wired yet: endpoints and pricing must be verified against "
             "Higgsfield's official API docs first (see IMPLEMENTATION_PLAN.md, Phase 3).")


class HiggsfieldProvider(Provider):
    key = "higgsfield"
    name = "Higgsfield (cloud AI video)"

    def get_capabilities(self) -> dict:
        return {"operations": ["text-to-video", "image-to-video", "talking presenter"],
                "verified": False, "note": "Capabilities will be read from the API once wired."}

    def validate_configuration(self) -> dict:
        has_key = bool(config.HIGGSFIELD_API_KEY)
        return {"available": False, "configured": has_key,
                "status": ("Key found. Generation not wired yet." if has_key else
                           "Add HIGGSFIELD_API_KEY=... to the .env file in the project root, then restart."),
                "cost": "unknown until pricing is verified"}

    def estimate_cost(self, request: dict) -> dict:
        raise ProviderNotReady(NOT_WIRED)

    def submit_generation(self, request: dict) -> str:
        raise ProviderNotReady(NOT_WIRED)

    def get_job_status(self, job_id: str) -> dict:
        raise ProviderNotReady(NOT_WIRED)

    def cancel_job(self, job_id: str) -> None:
        raise ProviderNotReady(NOT_WIRED)

    def retrieve_output(self, job_id: str) -> str:
        raise ProviderNotReady(NOT_WIRED)
