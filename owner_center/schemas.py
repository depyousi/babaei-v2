from __future__ import annotations
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator


class TelemetryPayload(BaseModel):
    """Strict aggregate-only payload. Unknown fields (especially customer data) are rejected."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    collected_at: datetime
    version: str = Field(min_length=1, max_length=40)
    total_users: int = Field(ge=0)
    total_orders: int = Field(ge=0)
    total_revenue: int = Field(ge=0)
    pending_payments: int = Field(ge=0)
    sanaei_panels: int = Field(ge=0)
    nexora_panels: int = Field(ge=0)

    @field_validator("collected_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("collected_at must include a timezone")
        return value
