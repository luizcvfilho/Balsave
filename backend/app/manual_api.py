"""Authenticated manual ledger writes using the existing financial session contract."""

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from app import auth, category_store, database, manual_store
from app.financial_snapshot import MAX_CENTS, REPORT_TIMEZONE
from app.pluggy_preview import response


router = APIRouter(prefix="/_internal/pluggy", include_in_schema=False)


def report_date(value: date) -> date:
    if not date(1900, 1, 1) <= value <= datetime.now(REPORT_TIMEZONE).date():
        raise ValueError("Select a supported date on or before the current reporting date.")
    return value


def visible_text(value: str) -> str:
    if re.search(r"[\x00-\x1f\x7f]", value):
        raise ValueError("Control characters are not allowed.")
    return " ".join(value.split())


class LedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID


class AccountInput(LedgerInput):
    create: StrictBool
    kind: Literal["bank", "credit_card"]
    name: str = Field(min_length=1, max_length=80)
    institution: str = Field(default="", max_length=80)
    openingCents: StrictInt = Field(ge=-MAX_CENTS, le=MAX_CENTS)
    openingOn: date
    limitCents: StrictInt | None = Field(default=None, ge=0, le=MAX_CENTS)
    lastFour: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    closingDay: StrictInt | None = Field(default=None, ge=1, le=31)
    dueDay: StrictInt | None = Field(default=None, ge=1, le=31)
    paymentAccountId: UUID | None = None

    @field_validator("name", "institution", mode="before")
    @classmethod
    def normalize(cls, value):
        return visible_text(value) if isinstance(value, str) else value

    @field_validator("openingOn")
    @classmethod
    def validate_date(cls, value: date) -> date:
        return report_date(value)

    @model_validator(mode="after")
    def billing(self):
        fields = (self.limitCents, self.lastFour, self.closingDay, self.dueDay, self.paymentAccountId)
        if self.kind == "bank" and any(value is not None for value in fields):
            raise ValueError("Billing details apply only to credit cards.")
        if self.kind == "credit_card" and (
            self.openingCents < 0 or self.closingDay is None or self.dueDay is None or self.paymentAccountId == self.id
        ):
            raise ValueError("Credit cards require billing days and valid opening debt and payment account.")
        return self


class ArchiveInput(LedgerInput):
    archived: StrictBool


class MovementInput(LedgerInput):
    create: StrictBool
    kind: Literal["expense", "income", "transfer"]
    accountId: UUID
    destinationId: UUID | None = None
    categoryId: UUID | None = None
    occurredOn: date
    description: str = Field(min_length=1, max_length=150)
    amountCents: StrictInt = Field(gt=0, le=MAX_CENTS)

    @field_validator("occurredOn")
    @classmethod
    def validate_date(cls, value: date) -> date:
        return report_date(value)

    @field_validator("description", mode="before")
    @classmethod
    def normalize(cls, value):
        return visible_text(value) if isinstance(value, str) else value

    @model_validator(mode="after")
    def transfer(self):
        if (self.kind == "transfer") != (self.destinationId is not None) or self.destinationId == self.accountId:
            raise ValueError("Transfers require a different destination account.")
        if self.categoryId and self.kind != "expense":
            raise ValueError("Only expenses accept a category.")
        return self


@router.get("/manual-status")
def manual_status(owner: UUID = Depends(auth.require_user)):
    try:
        with database.connect() as connection:
            active, = connection.execute("""SELECT EXISTS (SELECT 1 FROM balsave.accounts
                WHERE user_id = %s AND provider IS NULL AND currency = 'BRL' AND archived_at IS NULL)""", (owner,)).fetchone()
    except (KeyError, psycopg.Error):
        raise HTTPException(status_code=503, detail="Could not check manual accounts") from None
    return response({"hasManualAccounts": active})


@router.post("/manual-account")
def save_account(payload: AccountInput, owner: UUID = Depends(auth.require_user)):
    try:
        with database.connect() as connection:
            manual_store.save_account(connection, owner, payload.id, create=payload.create, kind=payload.kind,
                                      name=payload.name, institution=payload.institution, opening_cents=payload.openingCents,
                                      opening_on=payload.openingOn, limit_cents=payload.limitCents, last_four=payload.lastFour,
                                      closing_day=payload.closingDay, due_day=payload.dueDay,
                                      payment_account_id=payload.paymentAccountId)
    except manual_store.LedgerError as error:
        raise HTTPException(status_code=error.status, detail=error.code) from None
    except (KeyError, psycopg.Error):
        raise HTTPException(status_code=503, detail="Could not save the manual account") from None
    return response({"id": str(payload.id)})


@router.post("/manual-account-archive")
def archive_account(payload: ArchiveInput, owner: UUID = Depends(auth.require_user)):
    try:
        with database.connect() as connection:
            manual_store.archive_account(connection, owner, payload.id, archived=payload.archived)
    except manual_store.LedgerError as error:
        raise HTTPException(status_code=error.status, detail=error.code) from None
    except (KeyError, psycopg.Error):
        raise HTTPException(status_code=503, detail="Could not update the manual account's archive state") from None
    return response({"id": str(payload.id)})


@router.post("/manual-account-remove")
def remove_account(payload: LedgerInput, owner: UUID = Depends(auth.require_user)):
    try:
        with database.connect() as connection:
            manual_store.remove_account(connection, owner, payload.id)
    except manual_store.LedgerError as error:
        raise HTTPException(status_code=error.status, detail=error.code) from None
    except (KeyError, psycopg.Error):
        raise HTTPException(status_code=503, detail="Could not remove the manual account") from None
    return response({"id": str(payload.id)})


@router.post("/manual-movement")
def save_movement(payload: MovementInput, owner: UUID = Depends(auth.require_user)):
    try:
        with database.connect() as connection:
            manual_store.save_movement(connection, owner, payload.id, create=payload.create, kind=payload.kind,
                                       account_id=payload.accountId, destination_id=payload.destinationId,
                                       category_id=payload.categoryId, occurred_on=payload.occurredOn,
                                       description=payload.description, amount_cents=payload.amountCents)
    except manual_store.LedgerError as error:
        raise HTTPException(status_code=error.status, detail=error.code) from None
    except category_store.CategoryNotFound:
        raise HTTPException(status_code=404, detail="Ledger owner unavailable") from None
    except (KeyError, psycopg.Error):
        raise HTTPException(status_code=503, detail="Could not save the manual movement") from None
    return response({"id": str(payload.id)})
