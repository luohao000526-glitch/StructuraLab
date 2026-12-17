"""The rendering contract is shared only by the explicitly supported releases."""
import pytest
from pydantic import ValidationError

from apps.api.view_validation import ViewState
from test_view_exports_api import make_state, PNG


@pytest.mark.parametrize("version", ["0.6.0", "0.7.0", "1.0.0"])
def test_accept_explicit_view_versions_without_rewriting(version):
    file = {"id": "db52b368-6239-46bd-9852-f7dcc0a19aca", "project_id": "dd9c249f-08df-43ad-aa03-6722a0ef34a9",
            "sha256": "a" * 64, "format": "pdb", "name": "original.pdb"}
    state = make_state(file, {"models": [{"model_id": "7", "index": 0, "atom_count": 5}]}, PNG)
    state["app_version"] = version
    assert ViewState.model_validate(state).model_dump() == state


@pytest.mark.parametrize("version", ["0.5.0", "0.7.1", "0.8.0", "1.1.0"])
def test_unknown_versions_require_a_compatibility_decision(version):
    file = {"id": "db52b368-6239-46bd-9852-f7dcc0a19aca", "project_id": "dd9c249f-08df-43ad-aa03-6722a0ef34a9",
            "sha256": "a" * 64, "format": "pdb", "name": "original.pdb"}
    state = make_state(file, {"models": [{"model_id": "7", "index": 0, "atom_count": 5}]}, PNG)
    state["app_version"] = version
    with pytest.raises(ValidationError):
        ViewState.model_validate(state)
