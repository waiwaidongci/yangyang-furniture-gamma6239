from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.security import current_user, require
from src.schemas.wash import (
    DispenseInput, DispenseItem, MeasurementBatch, StockInput, StockItem,
    TrialAnalysis, TrialDetail, TrialInput, TrialItem,
)
from src.services import wash


router = APIRouter(prefix="/wash-trials", tags=["Paired wash trials"])


def _throttle(key, limit, request: Request, code):
    if not write_allowed(f"{key}:{request.client.host if request.client else 'local'}", limit):
        raise Problem(429, code, "Try again in the next minute.")


@router.get("", response_model=list[TrialItem])
def list_trials(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return wash.list_trials(limit, offset)


@router.post("", response_model=TrialItem, status_code=201)
def create_trial(
    data: TrialInput, request: Request, user=Depends(require(Role.ANALYST)),
):
    _throttle(f"wash-trial:{user['id']}", 10, request, "trial_limited")
    return wash.create_trial(data, user["id"])


@router.get("/{trial_id}", response_model=TrialDetail)
def detail(trial_id: UUID, _user=Depends(current_user)):
    return wash.detail(trial_id)


@router.post("/{trial_id}/measurements")
def measure(
    trial_id: UUID, data: MeasurementBatch, request: Request,
    user=Depends(require(Role.ANALYST)),
):
    _throttle(f"wash-measure:{user['id']}", 30, request, "measure_limited")
    return wash.record_measurements(trial_id, data, user["id"])


@router.get("/{trial_id}/analysis", response_model=TrialAnalysis)
def analysis(trial_id: UUID, _user=Depends(current_user)):
    return wash.read_analysis(trial_id)


router_stock = APIRouter(prefix="/wash-stock", tags=["Paired wash trials"])


@router_stock.get("", response_model=list[StockItem])
def stock(_user=Depends(current_user)):
    return wash.stock_levels()


@router_stock.put("", response_model=StockItem)
def set_stock(data: StockInput, user=Depends(require(Role.ANALYST))):
    return wash.set_stock(data, user["id"])


@router.post("/{trial_id}/dispense", response_model=DispenseItem)
def dispense(
    trial_id: UUID, data: DispenseInput, request: Request,
    user=Depends(require(Role.ANALYST)),
):
    _throttle(f"wash-dispense:{user['id']}", 60, request, "dispense_limited")
    return wash.dispense(trial_id, data, user["id"])
