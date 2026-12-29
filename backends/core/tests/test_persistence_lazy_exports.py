from __future__ import annotations

import pytest

from memorywell_core import persistence


def test_lazy_persistence_exports_support_dir_and_reject_unknown_names() -> None:
    assert "CosmosDocumentStore" in dir(persistence)
    missing = "MissingExport"
    with pytest.raises(AttributeError, match=missing):
        getattr(persistence, missing)
