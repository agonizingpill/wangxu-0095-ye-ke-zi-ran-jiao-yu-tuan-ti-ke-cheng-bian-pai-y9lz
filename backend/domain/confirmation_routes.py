"""Joint confirmation lists for a day's waiting cohorts."""

from datetime import date

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.confirmations import batch_view, cohort_entry, confirm_day, list_batches
from domain.contracts import ConfirmRequest

router = APIRouter(tags=["Joint confirmations"])


@router.post("/confirmations")
def confirm(data: ConfirmRequest, user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        view, reused = confirm_day(conn, data.day, user["id"])
        return {**view, "reused": reused}


@router.get("/confirmations")
def batches(day: date | None = None, _user=Depends(allow())):
    with transaction() as conn:
        return {"batches": list_batches(conn, day)}


@router.get("/confirmations/{batch_id}")
def batch_detail(batch_id: int, _user=Depends(allow())):
    with transaction() as conn:
        return batch_view(conn, batch_id)


@router.get("/cohorts/{code}/confirmation")
def cohort_confirmation(code: str, _user=Depends(allow())):
    with transaction() as conn:
        return cohort_entry(conn, code)
