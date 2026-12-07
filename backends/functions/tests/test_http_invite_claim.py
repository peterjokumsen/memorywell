import sys
from pathlib import Path

import azure.functions as func

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from http_invite_claim import http_invite_claim


def _req(params=None):
    return func.HttpRequest(
        method="POST",
        url="http://localhost/api/invites/claim",
        params=params or {},
        body=b"",
    )


def test_invite_claim_requires_token():
    response = http_invite_claim(_req())

    assert response.status_code == 400


def test_invite_claim_accepts_token_but_remains_stub():
    response = http_invite_claim(_req({"token": "test-token"}))

    assert response.status_code == 200
    assert response.get_body() == b'{"status": "stub", "claimed": false}'
