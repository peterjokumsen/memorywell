import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest

from memorywell_core.events import RecordingEventPublisher
from memorywell_core.invites import (
    InviteClaimRateLimiter,
    InviteClaimService,
    InviteToken,
)
from memorywell_core.persistence import InMemoryDocumentStore
from memorywell_core.security import AuthenticatedPrincipal

HOUSEHOLD_ID = "h1"
INVITE_ID = "invite-1"
TOKEN = "family-token-123"
NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)


def claimer() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal("user-invitee", "invitee@example.com", "aad")


def invite(
    token: str = TOKEN,
    status: str = "pending",
    expires_at: str | None = "2027-01-01",
    role: str | None = "Full Contributor",
    use_hash: bool = True,
) -> dict:
    result = {
        "id": INVITE_ID,
        "householdId": HOUSEHOLD_ID,
        "role": role,
        "canonicalRelation": "Cousin",
        "status": status,
        "displayAlias": "Cousin Bea",
    }
    if use_hash:
        result["tokenHash"] = InviteToken.hash(token)
    else:
        result["code"] = token
    if expires_at is not None:
        result["expiresAt"] = expires_at
    return result


async def seed(inv=None, contributors=()):
    documents = InMemoryDocumentStore()
    await documents.upsert_async("invites", inv or invite())
    await documents.upsert_async(
        "chronicles", {"id": "c1", "householdId": HOUSEHOLD_ID, "name": "Mila"}
    )
    for contributor in contributors:
        await documents.upsert_async("contributors", contributor)
    return documents


def service(documents, events, logger=None, limiter=None, now=NOW):
    return InviteClaimService(
        documents,
        events,
        limiter or InviteClaimRateLimiter(),
        logger,
        lambda: now,
    )


async def test_valid_token_claims_invite_creates_contributor_and_records_history() -> None:
    documents = await seed()
    events = RecordingEventPublisher()
    svc = service(documents, events)
    result = await svc.claim_async(claimer(), TOKEN, "Nana")
    assert result.succeeded
    assert result.status_code == 200
    response = result.document
    assert response is not None
    assert response["status"] == "claimed"
    assert response["displayAlias"] == "Nana"
    assert "tokenHash" not in response
    assert "token" not in response
    import json

    assert TOKEN not in json.dumps(response)
    stored_invite = await documents.get_async("invites", INVITE_ID)
    assert stored_invite is not None
    assert stored_invite["status"] == "claimed"
    assert stored_invite["claimedBy"] == "user-invitee"
    assert "code" not in stored_invite
    assert "token" not in stored_invite
    assert stored_invite["tokenHash"] == InviteToken.hash(TOKEN)
    assert response["contributorId"]
    assert stored_invite["contributorId"] == response["contributorId"]
    contributor = (await documents.list_async("contributors"))[0]
    assert contributor["userId"] == "user-invitee"
    assert contributor["role"] == "Full Contributor"
    assert contributor["canonicalRelation"] == "Cousin"
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["displayAlias"]["*"] == "Nana"
    assert contributor["promptCadence"]["c1"] == "monthly"
    history = (await documents.list_async("aliasHistory"))[0]
    assert history["sourceInviteId"] == INVITE_ID
    assert history["newAlias"] == "Nana"
    assert history["chronicleId"] == "c1"
    assert history["contributorId"] == contributor["id"]
    assert any(item.event_type == "invite.claimed" for item in events.events)
    assert any(item.event_type == "alias.updated" for item in events.events)
    assert not any(TOKEN in str(value) for item in events.events for value in item.data.values())


async def test_updating_existing_contributor_preserves_other_aliases_and_uses_canonical_map() -> (
    None
):
    existing = {
        "id": "contrib-existing",
        "householdId": HOUSEHOLD_ID,
        "userId": "user-invitee",
        "name": "Existing Name",
        "role": "Observer",
        "displayAlias": {"other": "Auntie", "c1": "Old Nana"},
        "promptCadence": {"c1": "weekly"},
    }
    documents = await seed(contributors=(existing,))
    events = RecordingEventPublisher()
    result = await service(documents, events).claim_async(claimer(), TOKEN, "Nana")
    assert result.succeeded
    contributors = await documents.list_async("contributors")
    assert len(contributors) == 1
    contributor = contributors[0]
    assert contributor["id"] == "contrib-existing"
    assert contributor["role"] == "Full Contributor"
    assert contributor["displayAlias"]["c1"] == "Nana"
    assert contributor["displayAlias"]["*"] == "Nana"
    assert contributor["displayAlias"]["other"] == "Auntie"
    assert contributor["promptCadence"]["c1"] == "weekly"
    history = (await documents.list_async("aliasHistory"))[0]
    assert history["previousAlias"] == "Old Nana"


async def test_legacy_plaintext_code_is_accepted_upgraded_and_removed() -> None:
    documents = await seed(invite(use_hash=False))
    result = await service(documents, RecordingEventPublisher()).claim_async(
        claimer(), TOKEN, "Nana"
    )
    assert result.succeeded
    stored = await documents.get_async("invites", INVITE_ID)
    assert stored is not None
    assert "code" not in stored
    assert stored["tokenHash"] == InviteToken.hash(TOKEN)


@pytest.mark.parametrize(
    ("status", "expires_at", "expected"),
    [
        ("pending", "2026-12-21", 410),
        ("revoked", "2027-01-01", 410),
        ("claimed", "2027-01-01", 409),
        ("pending", "not-a-date", 400),
    ],
)
async def test_invalid_lifecycle_tokens_are_rejected_without_leaking_token(
    status: str, expires_at: str, expected: int
) -> None:
    documents = await seed(invite(status=status, expires_at=expires_at))
    records: list[str] = []

    class RecordingHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    logger = logging.getLogger(f"test-invite-{status}-{expires_at}")
    logger.handlers = [RecordingHandler()]
    logger.setLevel(logging.DEBUG)
    with mock.patch.object(logger, "propagate", False):
        result = await service(documents, RecordingEventPublisher(), logger=logger).claim_async(
            claimer(), TOKEN, "Nana"
        )
    assert result.status_code == expected
    assert result.document is None
    assert TOKEN not in (result.error or "")
    assert all(TOKEN not in message for message in records)
    assert await documents.list_async("contributors") == []


async def test_unknown_token_is_rejected_safely() -> None:
    documents = await seed()
    result = await service(documents, RecordingEventPublisher()).claim_async(
        claimer(), "wrong-token", "Nana"
    )
    assert result.status_code == 400
    assert "wrong-token" not in (result.error or "")
    stored = await documents.get_async("invites", INVITE_ID)
    assert stored is not None
    assert stored["status"] == "pending"


async def test_duplicate_alias_and_missing_alias_are_rejected() -> None:
    existing = {
        "id": "contrib-existing",
        "householdId": HOUSEHOLD_ID,
        "name": "Other",
        "displayAlias": {"c1": "Nana"},
    }
    documents = await seed(contributors=(existing,))
    svc = service(documents, RecordingEventPublisher())
    conflict = await svc.claim_async(claimer(), TOKEN, "Nana")
    missing = await svc.claim_async(claimer(), TOKEN, " ")
    assert conflict.status_code == 409
    assert missing.status_code == 400
    assert len(await documents.list_async("contributors")) == 1


async def test_concurrent_claims_succeed_once_and_do_not_duplicate_contributors() -> None:
    inner = await seed()

    class HookStore:
        def __init__(self, wrapped):
            self._wrapped = wrapped

        @property
        def is_configured(self):
            return True

        async def get_async(self, *args, **kwargs):
            return await self._wrapped.get_async(*args, **kwargs)

        async def list_async(self, *args, **kwargs):
            return await self._wrapped.list_async(*args, **kwargs)

        async def upsert_async(self, container_name, document):
            if container_name == "invites":
                await asyncio.sleep(0.025)
            await self._wrapped.upsert_async(container_name, document)

        async def delete_async(self, *args, **kwargs):
            await self._wrapped.delete_async(*args, **kwargs)

    svc = service(HookStore(inner), RecordingEventPublisher())
    results = await asyncio.gather(
        svc.claim_async(claimer(), TOKEN, "Nana"),
        svc.claim_async(claimer(), TOKEN, "Nana"),
    )
    assert sum(1 for result in results if result.succeeded) == 1
    assert sum(1 for result in results if result.status_code == 409) == 1
    assert len(await inner.list_async("contributors")) == 1
    assert len(await inner.list_async("aliasHistory")) == 1


async def test_rate_limiter_rejects_excess_attempts() -> None:
    documents = await seed()
    limiter = InviteClaimRateLimiter(2, timedelta(minutes=1), lambda: NOW)
    svc = service(documents, RecordingEventPublisher(), limiter=limiter)
    first = await svc.claim_async(claimer(), "bad-1", "Nana")
    second = await svc.claim_async(claimer(), "bad-2", "Nana")
    third = await svc.claim_async(claimer(), "bad-3", "Nana")
    assert first.status_code == 400
    assert second.status_code == 400
    assert third.status_code == 429
    assert third.retry_after_seconds is not None
    assert third.retry_after_seconds > 0


async def test_contributor_write_failure_rolls_back_invite() -> None:
    inner = await seed()
    failed_once = False

    class HookStore:
        @property
        def is_configured(self):
            return True

        async def get_async(self, *args, **kwargs):
            return await inner.get_async(*args, **kwargs)

        async def list_async(self, *args, **kwargs):
            return await inner.list_async(*args, **kwargs)

        async def upsert_async(self, container_name, document):
            nonlocal failed_once
            if container_name == "contributors" and not failed_once:
                failed_once = True
                raise RuntimeError("write failed")
            await inner.upsert_async(container_name, document)

        async def delete_async(self, *args, **kwargs):
            await inner.delete_async(*args, **kwargs)

    svc = service(HookStore(), RecordingEventPublisher())
    result = await svc.claim_async(claimer(), TOKEN, "Nana")
    assert result.status_code == 500
    stored_invite = await inner.get_async("invites", INVITE_ID)
    assert stored_invite is not None
    assert stored_invite["status"] == "pending"
    assert "claimedBy" not in stored_invite
    assert await inner.list_async("contributors") == []
    assert await inner.list_async("aliasHistory") == []


def test_token_helpers_hash_and_parse_expiries() -> None:
    token = InviteToken.generate()
    assert len(token) >= 32
    assert InviteToken.hash(token) == InviteToken.hash(f" {token} ")
    assert InviteToken.matches(token, InviteToken.hash(token))
    assert not InviteToken.matches("other", InviteToken.hash(token))
    assert InviteToken.normalize(" token ") == "token"
    assert InviteToken.normalize("x" * (InviteToken.MAX_LENGTH + 1)) is None
    ok, end_of_day, normalized = InviteToken.try_resolve_expiry("2027-01-01", NOW)
    assert ok
    assert normalized == "2027-01-01"
    assert end_of_day == datetime(2027, 1, 1, 23, 59, 59, 999000, tzinfo=UTC)
    ok, _expires, default_expiry = InviteToken.try_resolve_expiry(None, NOW)
    assert ok
    assert default_expiry == "2027-01-05"
    assert InviteToken.try_resolve_expiry("nope", NOW)[0] is False
