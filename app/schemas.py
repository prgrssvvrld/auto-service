from datetime import date, datetime

from pydantic import BaseModel, Field

DateOnly = date


class LoginIn(BaseModel):
    login: str
    password: str


class RegisterIn(BaseModel):
    phone: str
    email: str
    password: str
    consent: bool
    full_name: str = ""


class PasswordChangeIn(BaseModel):
    old_password: str
    new_password: str


class RecoverRequestIn(BaseModel):
    email: str


class RecoverConfirmIn(BaseModel):
    token: str
    new_password: str


class WorkLineIn(BaseModel):
    work_id: int
    count: int = Field(ge=1)


class OrderCreateIn(BaseModel):
    state_number: str
    brand: str | None = None
    model: str | None = None
    mileage: int | None = None
    full_name: str | None = None
    phone: str | None = None
    email: str | None = None
    password: str | None = None
    works: list[WorkLineIn]
    planned_date: date | None = None
    decision: str


class DecideIn(BaseModel):
    decision: str


class StatusIn(BaseModel):
    status: str
    reason: str | None = None


class PartLineIn(BaseModel):
    part_id: int
    count: int = Field(ge=1)


class ActualIn(BaseModel):
    actual_time: int = Field(gt=0)
    parts: list[PartLineIn] = []


class AssignIn(BaseModel):
    order_id: int
    master_id: int
    date: DateOnly | None = None


class TakeIn(BaseModel):
    order_id: int


class PayIn(BaseModel):
    order_id: int


class CancelIn(BaseModel):
    reason: str


class ClientIn(BaseModel):
    full_name: str
    phone: str
    email: str | None = None
    password: str | None = None


class CarIn(BaseModel):
    state_number: str
    brand: str
    model: str
    mileage: int = 0


class CatalogWorkIn(BaseModel):
    title: str
    norm_time: int = Field(gt=0)
    price: float = Field(ge=0)


class CatalogPartIn(BaseModel):
    article: str
    title: str
    price: float = Field(ge=0)


class StaffIn(BaseModel):
    full_name: str
    phone: str
    email: str
    password: str | None = None
    role_name: str


class NotifySettingsIn(BaseModel):
    notify_email: bool = False
    notify_lk: bool = False


class PeriodIn(BaseModel):
    period_start: date
    period_end: date


class UserOut(BaseModel):
    id: int
    login: str
    full_name: str
    email: str | None
    phone: str | None
    role: str
    is_active: bool
    lifecycle: str


class OrderOut(BaseModel):
    id: int
    status: str
    created_date: datetime
    planned_date: date | None
    started_at: datetime | None
    completed_at: datetime | None
    cancel_reason: str | None
    is_paid: bool
    master_id: int | None
    client_id: int
    car_id: int
    state_number: str
    total_amount: float
    normal_time: int
    actual_time: int | None
    works: list[dict]
    parts: list[dict]
