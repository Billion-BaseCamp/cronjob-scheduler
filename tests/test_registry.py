import pytest

pytest.importorskip("playwright")
pytest.importorskip("nucleus")
pytest.importorskip("boto3")
pytest.importorskip("cryptography")


def test_check_itr_workflow_registered() -> None:
    from app.portal.workflows.registry import get_runner

    assert get_runner("CHECK_ITR_VERIFICATION") is not None
    assert get_runner("CHECK_ITR_STATUS_AY") is not None
    assert get_runner("DOWNLOAD_ITR_JSON") is not None
    assert get_runner("PARSE_ITR_JSON") is not None
    assert get_runner("DOWNLOAD_AIS_JSON") is not None
    assert get_runner("DOWNLOAD_26AS_TXT") is not None
    assert get_runner("CHECK_FORM67") is not None
    assert get_runner("DOWNLOAD_FORM67") is not None
    assert get_runner("CHECK_PORTAL_PASSWORD") is not None
    assert get_runner("CHECK_E_PROCEEDINGS_NOTICES") is not None
    assert get_runner("CHECK_OUTSTANDING_DEMAND") is not None
    assert get_runner("FETCH_FOREIGN_ASSETS") is not None
    assert get_runner("PARSE_FOREIGN_ASSETS") is not None
    assert get_runner("READ_JURISDICTION_DETAILS") is not None
    assert get_runner("CHECK_PENDING_ACTIONS_NOTICES") is None
    assert get_runner("unknown") is None
