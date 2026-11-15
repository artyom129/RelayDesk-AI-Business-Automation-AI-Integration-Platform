import math
import re

from pydantic import BaseModel, Field, field_validator

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")


class WebhookPayload(BaseModel):
    name: str = Field(default="", max_length=120)
    email: str = Field(max_length=180)
    company: str = Field(default="", max_length=160)
    message: str = Field(default="", max_length=5000)
    budget: float = 0
    source: str = Field(default="website", max_length=80)

    @field_validator("email")
    @classmethod
    def email_looks_real(cls, value: str) -> str:
        value = value.strip().lower()
        if not EMAIL.match(value):
            raise ValueError("email is not a valid address")
        return value

    @field_validator("budget")
    @classmethod
    def budget_is_a_real_amount(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0:
            raise ValueError("budget must be zero or a positive number")
        return value


class ManualRunRequest(BaseModel):
    payload: dict = Field(default_factory=dict)
