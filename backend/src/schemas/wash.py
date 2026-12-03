from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

METHOD_PATTERN = r"^[A-Za-z0-9._-]+$"
ID_PATTERN = r"^[A-Za-z0-9._-]+$"

Method = Annotated[str, Field(min_length=1, max_length=32, pattern=METHOD_PATTERN)]
ItemId = Annotated[str, Field(min_length=1, max_length=48, pattern=ID_PATTERN)]
Fabric = Annotated[str, Field(min_length=1, max_length=32, pattern=METHOD_PATTERN)]


class PieceInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    item_id: ItemId
    fabric: Fabric
    area_m2: float = Field(ge=0.05, le=25)
    absorbency_pct: float = Field(ge=0, le=100)
    soil_grade: int = Field(ge=1, le=5)
    retest_needed: int = Field(ge=0, le=1)
    queue_hours: float = Field(ge=0, le=72)
    measured_ml: float | None = Field(default=None, gt=0, le=8000)


class TrialInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    new_method: Method
    control_method: Method
    seed: int = Field(ge=0, le=2**31 - 1)
    pieces: list[PieceInput] = Field(min_length=1, max_length=2000)


class PairItem(BaseModel):
    pair_id: str
    ordinal: int
    fabric: str
    split: Literal["train", "holdout"]


class TrialItem(BaseModel):
    trial_id: UUID
    name: str
    new_method: str
    control_method: str
    seed: int
    checksum: str
    pieces: int
    pairs: int
    train_pieces: int
    holdout_pieces: int
    created_at: datetime


class TrialDetail(TrialItem):
    pair_draw: list[PairItem]
    piece_assignments: list[dict[str, Any]]


class MeasurementInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    item_id: ItemId
    measured_ml: float = Field(gt=0, le=8000)


class MeasurementBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    measurements: list[MeasurementInput] = Field(min_length=1, max_length=2000)


class StockInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Method
    stock_ml: int = Field(ge=0, le=1_000_000)


class StockItem(BaseModel):
    method: str
    stock_ml: int
    updated_at: datetime


class DispenseInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    item_id: ItemId
    request_key: str = Field(min_length=1, max_length=96)


class DispenseItem(BaseModel):
    dispense_id: UUID
    trial_id: UUID
    item_id: str
    request_key: str
    pair_id: str
    split: str
    assigned_arm: str
    assigned_method: str
    dispensed_method: str
    substituted: bool
    estimated_ml: float
    portion_ml: int
    stock_after_ml: int
    replayed: bool
    created_at: datetime


class DispenseEvidence(BaseModel):
    item_id: str
    pair_id: str
    split: str
    assigned_arm: str
    assigned_method: str
    dispensed_method: str
    substituted: bool
    estimated_ml: float
    portion_ml: int
    stock_after_ml: int
    request_key: str
    created_at: datetime


class TrialAnalysis(TrialItem):
    status: str
    pending_pieces: int
    analysis: dict[str, Any] | None
    dispenses: list[DispenseEvidence] = []
    detail: str | None = None
