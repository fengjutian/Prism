"""Tenant-specific gateway policy, supplied by trusted deployment configuration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt


class ModelGovernancePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    strategy: Literal["ordered", "cost", "quality"] = "ordered"
    daily_tokens: NonNegativeInt | None = None
    daily_cost_micros: NonNegativeInt | None = None
    departments: dict[str, str] = Field(default_factory=dict)
    quality: dict[str, NonNegativeInt] = Field(default_factory=dict)
    alert_cost_micros: NonNegativeInt | None = None
    spike_multiple: float = Field(default=3.0, gt=1, allow_inf_nan=False)
    min_samples: int = Field(default=10, ge=1)
