# Voice and photo pipeline

## Provisioned resources

`infra/modules/storage.bicep` defines private `voice-notes` and `photos` blob
containers. `infra/modules/servicebus.bicep` defines the `transcription` queue.
These resources are provisioned infrastructure, not proof of an end-to-end media
workflow.

## Current code

- `backends/api/main.py` exposes `POST /uploads`, but currently reads the
  request body and returns filename/size metadata; it does not persist the file
  to Blob Storage or enqueue a job.
- `backends/functions/sb_transcription` receives a Service Bus message and logs
  its parsed fields. It does not currently call a speech-to-text service or
  write a transcript.
- Photo upload, compression, and retrieval are not wired end-to-end.

## Intended flow

The planned flow is upload to Blob Storage, enqueue a Service Bus job for voice
notes, transcribe the audio, and associate the transcript and media with the
chronicle. Implement and verify this in a phase brief before treating it as
available behavior.
