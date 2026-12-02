"""Project the local ledger into the financial reports using exact BRL cents."""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from uuid import UUID


@dataclass(frozen=True)
class Account:
    id: UUID
    name: str
    kind: str
    institution: str
    opening_cents: int
    opening_on: date | None
    limit_cents: int | None
    last_four: str | None
    archived: bool
    closing_day: int | None
    due_day: int | None
    payment_account_id: UUID | None


@dataclass(frozen=True)
class Entry:
    id: UUID
    account_id: UUID
    category_id: UUID | None
    occurred_on: date
    description: str
    amount_cents: int
    direction: str
    kind: str
    counterpart_of: UUID | None
    invoice_due_on: date | None
    category_unclassified: bool = False

    @property
    def signed_cents(self) -> int:
        return self.amount_cents if self.direction == "credit" else -self.amount_cents


def next_month(day: date) -> date:
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def day_in_month(month: date, day: int) -> date:
    return month.replace(day=min(day, monthrange(month.year, month.month)[1]))


def invoice_due_on(purchase_on: date, closing_day: int, due_day: int) -> date:
    month = purchase_on.replace(day=1)
    if purchase_on > day_in_month(month, closing_day):
        month = next_month(month)
    return day_in_month(next_month(month) if due_day <= closing_day else month, due_day)


def card_invoice(account: Account, entries: list[Entry]) -> dict | None:
    if account.closing_day is None or account.due_day is None or account.opening_on is None:
        return None
    buckets = defaultdict(lambda: {"totalCents": 0, "transactionIds": []})
    if account.opening_cents:
        due = invoice_due_on(account.opening_on, account.closing_day, account.due_day)
        buckets[due]["totalCents"] = account.opening_cents
    for entry in entries:
        if entry.kind == "expense":
            due = entry.invoice_due_on or invoice_due_on(entry.occurred_on, account.closing_day, account.due_day)
            buckets[due]["totalCents"] += entry.amount_cents
            buckets[due]["transactionIds"].append(str(entry.id))

    remaining_payments = sum(entry.amount_cents for entry in entries if entry.direction == "credit")
    for due, bucket in sorted(buckets.items()):
        paid = min(remaining_payments, bucket["totalCents"])
        remaining_payments -= paid
        if paid < bucket["totalCents"]:
            return {**bucket, "totalCents": bucket["totalCents"] - paid, "dueDate": due.isoformat()}
    return None


def monthly_balances(account: Account, entries: list[Entry], as_of: date) -> dict[str, int]:
    # Infer the first covered month from existing entries if the reference date predates this feature.
    month = (account.opening_on or min((entry.occurred_on for entry in entries), default=as_of)).replace(day=1)
    balance = account.opening_cents
    changes: dict[date, int] = defaultdict(int)
    for entry in entries:
        changes[entry.occurred_on.replace(day=1)] += entry.signed_cents
    months = {}
    while month <= as_of:
        balance += changes[month]
        months[month.strftime("%Y-%m")] = balance
        month = next_month(month)
    return months


def project(accounts: list[Account], entries: list[Entry], as_of: date) -> dict:
    by_id = {account.id: account for account in accounts}
    entries_by_account: dict[UUID, list[Entry]] = defaultdict(list)
    transactions = []
    transfers = {entry.id: entry for entry in entries if entry.kind == "transfer" and not entry.counterpart_of}
    counterpart_by_debit = {entry.counterpart_of: entry for entry in entries if entry.counterpart_of}
    for entry in entries:
        account = by_id[entry.account_id]
        entries_by_account[account.id].append(entry)
        source = "cardId" if account.kind == "credit_card" else "accountId"
        transaction = {"id": str(entry.id), "manualId": str(entry.counterpart_of or entry.id),
                       source: str(account.id), "date": entry.occurred_on.isoformat(), "name": entry.description,
                       "kind": entry.kind, "amountCents": entry.amount_cents,
                       "balanceImpactCents": entry.signed_cents if source == "accountId" else 0}
        if entry.kind in ("expense", "income"):
            transaction["receivableEligible"] = True
        if entry.kind == "expense":
            transaction["_localCategoryId"] = str(entry.category_id) if entry.category_id else None
            transaction["_localUnclassified"] = entry.category_unclassified
            transaction["category"] = "Sem categoria"
            transaction["categoryKey"] = "uncategorized"
            transaction["categorySource"] = "unclassified"
            transaction["categoryNeedsReview"] = False
        if entry.kind == "transfer":
            counterpart = transfers.get(entry.counterpart_of) if entry.counterpart_of else counterpart_by_debit.get(entry.id)
            transaction["direction"] = "in" if entry.direction == "credit" else "out"
            transaction["internalTransfer"] = "account"
            if counterpart:
                transaction["counterpartId"] = str(counterpart.id)
                transaction["transferAccountId"] = str(counterpart.account_id)
        transactions.append(transaction)

    data = {"accounts": [], "cards": [], "archivedAccounts": [], "archivedCards": [],
            "transactions": transactions, "manualBalanceSnapshots": []}
    snapshots: dict[str, list[dict]] = defaultdict(list)
    for account in accounts:
        account_entries = entries_by_account[account.id]
        bank = account.institution or account.name
        record = {"id": str(account.id), "name": account.name, "bank": bank, "manual": {
            "institution": account.institution, "openingCents": account.opening_cents,
            "openingOn": account.opening_on.isoformat() if account.opening_on else None,
            "closingDay": account.closing_day, "dueDay": account.due_day,
            "paymentAccountId": str(account.payment_account_id) if account.payment_account_id else None,
            "archived": account.archived,
        }}
        net = sum(entry.signed_cents for entry in account_entries)
        if account.kind == "bank":
            record["balanceCents"] = account.opening_cents + net
            data["archivedAccounts" if account.archived else "accounts"].append(record)
            for month, balance in monthly_balances(account, account_entries, as_of).items():
                snapshots[month].append({"id": str(account.id), "bank": bank, "balanceCents": balance})
        else:
            used = max(0, account.opening_cents - net)
            record.update(lastFour=account.last_four or "", limitCents=account.limit_cents, usedCents=used,
                          openInvoice=card_invoice(account, account_entries), installments=[])
            data["archivedCards" if account.archived else "cards"].append(record)
    data["manualBalanceSnapshots"] = [{"month": month, "accounts": rows} for month, rows in sorted(snapshots.items())]
    return data
