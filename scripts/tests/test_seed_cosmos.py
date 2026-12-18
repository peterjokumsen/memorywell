"""Cosmos-facing tests for scripts/seed.py: client resolution, containers,
upserts, and the seeded household.

Pure: FakeCosmosDb stands in for the database. Live Cosmos behavior and the
run-twice idempotency check against a real account are verified manually with
`scripts/verify-seed.sh`.

Role labels are not asserted, only counts; the current labels are described in
`docs/UX.md`.
"""

import json

import pytest
import seed
from fakes import FakeCosmosDb, FakePartitionKey

# UX.md cadence options: none | special-occasions | monthly | weekly.
VALID_CADENCES = {"none", "special-occasions", "monthly", "weekly"}


# --- resolve_cosmos ----------------------------------------------------------


@pytest.fixture
def cosmos_env(monkeypatch):
    monkeypatch.setenv("COSMOS_ENDPOINT", "https://cosmos-test.documents.azure.com:443/")
    monkeypatch.setenv("COSMOS_DATABASE", "memorywell")
    return monkeypatch


def test_resolve_cosmos_uses_env_and_identity(cosmos_env, monkeypatch):
    """Cosmos is keyless: endpoint + database from env, credential from the SDK.

    The account has disableLocalAuth: true, so there is no key to pass and
    passing one would be wrong, not merely redundant.
    """
    created = {}

    class StubClient:
        def __init__(self, endpoint, credential=None, **kwargs):
            created["endpoint"] = endpoint
            created["credential"] = credential
            self.db = FakeCosmosDb()

    monkeypatch.setattr(seed, "CosmosClient", StubClient)

    client, database, endpoint = seed.resolve_cosmos()

    assert endpoint == "https://cosmos-test.documents.azure.com:443/"
    assert database == "memorywell"
    assert created["endpoint"] == "https://cosmos-test.documents.azure.com:443/"
    assert created["credential"] is not None, "Cosmos must authenticate with an identity"
    assert client is not None


def test_resolve_cosmos_requires_endpoint(cosmos_env, monkeypatch):
    """A missing COSMOS_ENDPOINT must stop the seed before any Azure call."""
    cosmos_env.delenv("COSMOS_ENDPOINT")
    with pytest.raises(SystemExit):
        seed.resolve_cosmos()


# --- container ---------------------------------------------------------------


def test_container_finds_existing_container_without_recreating():
    """The containers already exist (deployed by cosmos.bicep).

    Recreating with different settings would silently diverge from the deployed
    indexing policy, so the happy path is finding, not creating.
    """
    db = FakeCosmosDb(container_names=("memories",))
    seed.container(db, "memories")

    assert db.create_container_calls == [], "memories already exists; do not recreate it"


def test_container_creates_with_chronicle_partition_key():
    """Partition keys are fixed by cosmos.bicep: /chronicleId for the
    chronicle-scoped containers, /id for households, /householdId for the rest.
    This asserts memories, which is the one that also carries the vector index."""
    db = FakeCosmosDb()
    seed.container(db, "memories")

    assert len(db.create_container_calls) == 1
    call = db.create_container_calls[0]
    pk = call["partition_key"]
    path = pk.path if isinstance(pk, FakePartitionKey) else getattr(pk, "path", None)
    assert path == "/chronicleId", f"memories partitions on /chronicleId, got {path!r}"


# --- upsert ------------------------------------------------------------------


def test_upsert_uses_upsert_not_create():
    """create_item raises 409 on the second run; upsert_item is the contract."""
    db = FakeCosmosDb(container_names=("memories",))
    seed.upsert(db, "memories", {"id": "mem-seed-1", "body": "x"})

    container = db.get_container_client("memories")
    assert container.create_calls == [], "must never use create_item"
    assert len(container.upsert_calls) == 1


def test_upsert_is_safe_to_repeat():
    """Running the same doc twice leaves one item, not two."""
    db = FakeCosmosDb(container_names=("memories",))
    seed.upsert(db, "memories", {"id": "mem-seed-1", "body": "x"})
    seed.upsert(db, "memories", {"id": "mem-seed-1", "body": "x"})

    assert db.count_in("memories") == 1, "second write must overwrite, not duplicate"


# --- seed_cosmos -------------------------------------------------------------


@pytest.fixture
def seeded():
    """Run seed_cosmos against a db holding all nine containers."""
    names = (
        "households",
        "chronicles",
        "contributors",
        "invites",
        "prompts",
        "memories",
        "transcripts",
        "flags",
        "aliasHistory",
    )
    db = FakeCosmosDb(container_names=names)
    seed.seed_cosmos(db)
    return db


def test_seed_cosmos_writes_one_household(seeded):
    assert seeded.count_in("households") == 1


def test_seed_cosmos_writes_both_chronicles(seeded):
    assert seeded.count_in("chronicles") == len(seed.CHRONICLE_IDS) == 2


def test_seed_cosmos_writes_four_contributors(seeded):
    """2 owners + 1 Full Contributor + 1 Observer (AGENTS.md).

    Counts, not role labels: the vocabulary is prose in AGENTS.md and is not
    pinned to string values yet.
    """
    assert seeded.count_in("contributors") == 4


def test_seed_cosmos_contributors_have_owner_managed_fields(seeded):
    """contact / relation / status are owner-managed contributor fields."""
    for doc in seeded.docs_in("contributors"):
        assert {"contact", "relation", "status"} <= set(doc), (
            f"contributor {doc.get('id')} missing owner-managed fields"
        )


def test_seed_cosmos_contributors_have_per_chronicle_maps(seeded):
    """displayAlias and promptCadence are per-chronicle, contributor-managed maps."""
    for doc in seeded.docs_in("contributors"):
        assert "displayAlias" in doc, f"contributor {doc.get('id')} missing displayAlias map"
        assert "promptCadence" in doc, f"contributor {doc.get('id')} missing promptCadence map"


def test_seed_cosmos_prompt_cadence_values_are_valid(seeded):
    """Cadence options: none | special-occasions | monthly | weekly."""
    for doc in seeded.docs_in("contributors"):
        for chronicle_id, cadence in doc.get("promptCadence", {}).items():
            assert cadence in VALID_CADENCES, (
                f"contributor {doc.get('id')} chronicle {chronicle_id} has "
                f"promptCadence {cadence!r}, expected one of {sorted(VALID_CADENCES)}"
            )


def test_seed_cosmos_exercises_weekly_and_default_monthly(seeded):
    """The brief asks for one 'weekly' and one default 'monthly'.

    monthly is the default, so a seed that only ever sets
    'weekly' would not prove the default path works.
    """
    cadences = {
        cadence
        for doc in seeded.docs_in("contributors")
        for cadence in doc.get("promptCadence", {}).values()
    }
    assert "weekly" in cadences, "expected at least one 'weekly' cadence"
    assert "monthly" in cadences, "expected at least one 'monthly' cadence (the default)"


def test_seed_cosmos_writes_one_memory(seeded):
    assert seeded.count_in("memories") == 1


def test_seed_cosmos_memory_snapshots_the_authoring_alias(seeded):
    """aliasAtWriteTime freezes the alias used at write time (AGENTS.md), so a
    later rename cannot retroactively change what a memory appears to have said."""
    memory = seeded.docs_in("memories")[0]
    assert "aliasAtWriteTime" in memory, "memory must snapshot aliasAtWriteTime"
    assert memory.get("contributorId"), "memory must record contributorId"


def test_seed_cosmos_memory_is_multi_turn_ready(seeded):
    """promptId / parentMemoryId / turnCount / conversationId exist even though
    the flow is single-shot (AGENTS.md)."""
    memory = seeded.docs_in("memories")[0]
    for field in ("promptId", "parentMemoryId", "turnCount", "conversationId"):
        assert field in memory, f"memory missing {field} (schema is multi-turn-ready)"


def test_seed_cosmos_writes_pending_flags(seeded):
    """The review queue needs one pending memory flag and one pending alias
    request, both carrying the household/chronicle the BFF filters on."""
    flags = seeded.docs_in("flags")
    assert len(flags) == 2
    assert {doc["type"] for doc in flags} == {"memory", "alias"}
    assert {doc["status"] for doc in flags} == {"pending"}
    for doc in flags:
        assert doc["householdId"] == seed.HOUSEHOLD_ID
        assert doc["chronicleId"] in seed.CHRONICLE_IDS
        assert doc.get("contributorId")
    alias_flag = next(doc for doc in flags if doc["type"] == "alias")
    assert alias_flag.get("requestedAlias")


def test_seed_cosmos_writes_alias_history(seeded):
    history = seeded.docs_in("aliasHistory")
    assert len(history) == 1
    assert history[0]["householdId"] == seed.HOUSEHOLD_ID
    assert history[0].get("previousAlias")
    assert history[0].get("newAlias")


def test_every_seeded_document_is_json_serializable(seeded):
    """No datetime (or any other non-JSON type) may reach an item body.

    Cosmos stores JSON and the SDK hands the body to the stdlib json encoder,
    which has no handler for datetime — a raw one raises `TypeError: Object of
    type datetime is not JSON serializable` inside upsert_item. FakeCosmosDb
    stores dicts as given, so without this test the failure only appears against
    a live account, and on the first document written, which points the reader at
    the wrong line.

    now_iso() is what keeps createdAt a string; this pins the property rather
    than the helper, so any future timestamp field is covered too.
    """
    for name in ("households", "chronicles", "contributors", "memories"):
        for doc in seeded.docs_in(name):
            json.dumps(doc)  # raises TypeError on a datetime


def test_created_at_is_an_iso_utc_string(seeded):
    """The `Z` suffix, not `+00:00`: it is the form Cosmos documents carry, and
    datetime.fromisoformat reads it back on 3.11+."""
    for name in ("households", "chronicles", "memories"):
        for doc in seeded.docs_in(name):
            created_at = doc["createdAt"]
            assert isinstance(created_at, str)
            assert created_at.endswith("Z"), f"{name}/{doc.get('id')}: {created_at!r}"


def test_seed_cosmos_is_idempotent():
    """Running twice leaves identical counts — the read-only verify check."""
    names = ("households", "chronicles", "contributors", "memories", "flags", "aliasHistory")
    first = FakeCosmosDb(container_names=names)
    seed.seed_cosmos(first)
    counts_first = {name: first.count_in(name) for name in names}

    second = FakeCosmosDb(container_names=names)
    seed.seed_cosmos(second)
    counts_second = {name: second.count_in(name) for name in names}

    assert counts_first == counts_second
