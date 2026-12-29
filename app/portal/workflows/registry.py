from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from app.portal.workflows.check_e_proceedings_notices import (
    run_check_e_proceedings_notices,
)
from app.portal.workflows.check_form67 import run_check_form67
from app.portal.workflows.check_portal_password import run_check_portal_password
from app.portal.workflows.check_itr_status_ay import run_check_itr_status_ay
from app.portal.workflows.check_itr_verification import run_check_itr_verification
from app.portal.workflows.download_ais_json import run_download_ais_json
from app.portal.workflows.download_26as_txt import run_download_26as_txt
from app.portal.workflows.download_form67 import run_download_form67
from app.portal.workflows.download_itr_json import run_download_itr_json
from app.portal.workflows.parse_itr_json import run_parse_itr_json
from app.portal.workflows.check_outstanding_demand import run_check_outstanding_demand
from app.portal.workflows.fetch_foreign_assets import run_fetch_foreign_assets
from app.portal.workflows.parse_foreign_assets import run_parse_foreign_assets
from app.portal.workflows.read_jurisdiction_details import (
    run_read_jurisdiction_details_workflow,
)

Runner = Callable[[Any, Any], Awaitable[None]]

REGISTRY: dict[str, Runner] = {
    "CHECK_ITR_VERIFICATION": run_check_itr_verification,
    "CHECK_ITR_STATUS_AY": run_check_itr_status_ay,
    "DOWNLOAD_ITR_JSON": run_download_itr_json,
    "PARSE_ITR_JSON": run_parse_itr_json,
    "DOWNLOAD_AIS_JSON": run_download_ais_json,
    "DOWNLOAD_26AS_TXT": run_download_26as_txt,
    "CHECK_FORM67": run_check_form67,
    "DOWNLOAD_FORM67": run_download_form67,
    "CHECK_PORTAL_PASSWORD": run_check_portal_password,
    "CHECK_E_PROCEEDINGS_NOTICES": run_check_e_proceedings_notices,
    "CHECK_OUTSTANDING_DEMAND": run_check_outstanding_demand,
    "FETCH_FOREIGN_ASSETS": run_fetch_foreign_assets,
    "PARSE_FOREIGN_ASSETS": run_parse_foreign_assets,
    "READ_JURISDICTION_DETAILS": run_read_jurisdiction_details_workflow,
}


def get_runner(name: str) -> Runner | None:
    return REGISTRY.get((name or "").strip().upper())
