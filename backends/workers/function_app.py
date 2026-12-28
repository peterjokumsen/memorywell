"""Azure Functions Python v2 host for MemoryWell background Workers."""

from __future__ import annotations

import azure.functions as func

from memorywell_workers.application import create_worker_application

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)
worker = create_worker_application()


@app.cosmos_db_trigger_v3(
    arg_name="documents",
    database_name="memorywell",
    collection_name="memories",
    connection_string_setting="CosmosDBConnection",
    lease_collection_name="leases",
    lease_connection_string_setting="CosmosDBConnection",
    lease_database_name="memorywell",
    create_lease_collection_if_not_exists=False,
    start_from_beginning=False,
)
async def cosmos_changefeed(documents: func.DocumentList) -> None:
    await worker.cosmos_changefeed.run_async([dict(document) for document in documents])


@app.timer_trigger(
    arg_name="timer",
    schedule="0 0 8 * * *",
    run_on_startup=False,
)
async def timer_cadence(timer: func.TimerRequest) -> None:
    await worker.timer_cadence.run_async(is_past_due=bool(timer.past_due))


@app.queue_trigger(
    arg_name="message",
    queue_name="cadence",
    connection="AzureWebJobsStorage",
)
async def queue_cadence(message: str) -> None:
    await worker.queue_cadence.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="transcription",
    connection="AzureWebJobsStorage",
)
async def queue_transcription(message: str) -> None:
    await worker.queue_transcription.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="memory-writer",
    connection="AzureWebJobsStorage",
)
async def queue_memory_writer(message: str) -> None:
    await worker.queue_memory_writer.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="memory-digest",
    connection="AzureWebJobsStorage",
)
async def queue_memory_digest(message: str) -> None:
    await worker.queue_memory_digest.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="guardian-review",
    connection="AzureWebJobsStorage",
)
async def queue_guardian_review(message: str) -> None:
    await worker.queue_guardian_review.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="owner-review",
    connection="AzureWebJobsStorage",
)
async def queue_owner_review(message: str) -> None:
    await worker.queue_owner_review.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="alias-requested",
    connection="AzureWebJobsStorage",
)
async def queue_alias_requested(message: str) -> None:
    await worker.queue_alias_requested.run_async(message)


@app.queue_trigger(
    arg_name="message",
    queue_name="alias-updated",
    connection="AzureWebJobsStorage",
)
async def queue_alias_updated(message: str) -> None:
    await worker.queue_alias_updated.run_async(message)
