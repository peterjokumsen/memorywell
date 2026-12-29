"""Server-authoritative BFF session endpoint."""

from __future__ import annotations

import json
from typing import Any

from memorywell_core.security import AuthenticatedPrincipal

from .authorization import BffAuthorizationService
from .instance_owner import BffInstanceOwnerService
from .models import BffResult


class BffSessionService:
    def __init__(
        self,
        authorization: BffAuthorizationService,
        owners: BffInstanceOwnerService,
        store: Any,
    ) -> None:
        self._authorization = authorization
        self._owners = owners
        self._store = store

    async def get_async(self, principal: AuthenticatedPrincipal | None) -> BffResult:
        if principal is None:
            return self._error(401, "Unauthorized")
        if not self._store.is_configured:
            return self._error(503, "Cosmos not configured")
        authorization = self._authorization.request_scope()
        memberships = await authorization.resolve_memberships_async(principal)
        can_initialize = len(
            memberships
        ) == 0 and await self._owners.can_initialize_household_async(principal)
        if memberships:
            status = "ready"
        elif can_initialize:
            status = "setup_required"
        else:
            status = "unassigned"
        payload = {
            "status": status,
            "user": {
                "userId": principal.user_id,
                "displayName": principal.user_details,
                "identityProvider": principal.identity_provider,
            },
            "memberships": [
                {
                    "householdId": membership.household_id,
                    "contributorId": membership.contributor_id,
                    "role": membership.role.display_name,
                }
                for membership in memberships
            ],
            "canInitializeHousehold": can_initialize,
        }
        return BffResult.json_result(200, json.dumps(payload, separators=(",", ":")))

    @staticmethod
    def _error(status: int, detail: str) -> BffResult:
        return BffResult.json_result(status, json.dumps({"detail": detail}, separators=(",", ":")))
