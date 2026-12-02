"""Persist an authenticated user's local accounts and movements in PostgreSQL."""

from datetime import date
from uuid import UUID

from app import category_store, manual_finance, receivable_store
from app.financial_snapshot import MAX_CENTS
from app.manual_finance import Account, Entry


class LedgerError(ValueError):
    def __init__(self, code: str, status: int = 409):
        self.code = code
        self.status = status
        super().__init__(code)


ACCOUNT_FIELDS = "id, name, kind, institution, opening_balance_cents, opening_balance_on, limit_cents, last_four, archived_at IS NOT NULL, closing_day, due_day, payment_account_id"
ENTRY_FIELDS = "id, account_id, category_id, occurred_on, description, (amount * 100)::bigint, direction, kind, manual_counterpart_of, invoice_due_on, category_unclassified"


def lock_owner(connection, owner: UUID, *, read_only: bool = False) -> None:
    name = f"balsave:manual-ledger:{owner}"
    if read_only:
        connection.execute("SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))", (name,))
    else:
        connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (name,))


def read(connection, owner: UUID, as_of: date) -> dict:
    lock_owner(connection, owner, read_only=True)
    accounts = [Account(*row) for row in connection.execute(
        f"SELECT {ACCOUNT_FIELDS} FROM balsave.accounts WHERE user_id = %s AND provider IS NULL AND currency = 'BRL' ORDER BY name, id",
        (owner,),
    )]
    entries = [Entry(*row) for row in connection.execute(
        f"""SELECT {ENTRY_FIELDS} FROM balsave.transactions
        WHERE user_id = %s AND account_id = ANY(%s) AND external_id IS NULL
            AND currency = 'BRL' AND status = 'posted' AND occurred_on <= %s
            AND kind IN ('expense', 'income', 'transfer')
        ORDER BY occurred_on, id""", (owner, [account.id for account in accounts], as_of),
    )]
    return manual_finance.project(accounts, entries, as_of)


def get_account(connection, owner: UUID, account_id: UUID) -> Account | None:
    row = connection.execute(
        f"""SELECT {ACCOUNT_FIELDS} FROM balsave.accounts
        WHERE user_id = %s AND id = %s AND provider IS NULL AND currency = 'BRL'""", (owner, account_id),
    ).fetchone()
    return Account(*row) if row else None


def active_account(connection, owner: UUID, account_id: UUID) -> Account:
    account = get_account(connection, owner, account_id)
    if account is None:
        raise LedgerError("account_unavailable", 404)
    if account.archived:
        raise LedgerError("account_archived")
    return account


def check_total(connection, owner: UUID) -> None:
    total, = connection.execute("""
        SELECT
            (SELECT COALESCE(sum(abs(opening_balance_cents::numeric) + COALESCE(limit_cents, 0)), 0)
             FROM balsave.accounts WHERE user_id = %s AND provider IS NULL AND currency = 'BRL') +
            (SELECT COALESCE(sum(amount * 100), 0) FROM balsave.transactions
             WHERE user_id = %s AND external_id IS NULL AND currency = 'BRL')
    """, (owner, owner)).fetchone()
    if total > MAX_CENTS:
        raise LedgerError("amount_out_of_range", 422)


def save_account(connection, owner: UUID, account_id: UUID, *, create: bool, kind: str, name: str, institution: str,
                 opening_cents: int, opening_on: date, limit_cents: int | None, last_four: str | None,
                 closing_day: int | None, due_day: int | None, payment_account_id: UUID | None) -> None:
    lock_owner(connection, owner)
    existing = get_account(connection, owner, account_id)
    if create and existing:
        if existing != Account(account_id, name, kind, institution, opening_cents, opening_on, limit_cents,
                               last_four, False, closing_day, due_day, payment_account_id):
            raise LedgerError("create_conflict")
        return
    if not create:
        existing = active_account(connection, owner, account_id)
        if existing.kind != kind:
            raise LedgerError("account_kind_conflict")
        first_entry, = connection.execute(
            "SELECT min(occurred_on) FROM balsave.transactions WHERE user_id = %s AND account_id = %s",
            (owner, account_id),
        ).fetchone()
        if first_entry and opening_on > first_entry:
            raise LedgerError("opening_after_movement")
    if payment_account_id:
        payment_account = active_account(connection, owner, payment_account_id)
        if payment_account.kind != "bank":
            raise LedgerError("invalid_payment_account", 422)
    metadata = (name, institution, opening_cents, opening_on, limit_cents, last_four, closing_day, due_day, payment_account_id)
    if create:
        row = connection.execute(
            """INSERT INTO balsave.accounts (user_id, id, kind, currency, name, institution,
                opening_balance_cents, opening_balance_on, limit_cents, last_four, closing_day, due_day, payment_account_id)
            VALUES (%s, %s, %s, 'BRL', %s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING RETURNING id""",
            (owner, account_id, kind, *metadata),
        ).fetchone()
        if row is None:
            raise LedgerError("account_unavailable", 404)
    else:
        connection.execute(
            """UPDATE balsave.accounts SET name = %s, institution = %s, opening_balance_cents = %s,
                opening_balance_on = %s, limit_cents = %s, last_four = %s, closing_day = %s, due_day = %s, payment_account_id = %s
            WHERE user_id = %s AND id = %s""", (*metadata, owner, account_id),
        )
    check_total(connection, owner)


def has_unsettled_balance(connection, owner: UUID, account: Account) -> bool:
    net, pending = connection.execute(
        """SELECT COALESCE(sum(CASE direction WHEN 'credit' THEN amount ELSE -amount END)
            FILTER (WHERE status = 'posted'), 0) * 100, count(*) FILTER (WHERE status = 'pending')
        FROM balsave.transactions WHERE user_id = %s AND account_id = %s AND currency = 'BRL'""",
        (owner, account.id),
    ).fetchone()
    opening = account.opening_cents if account.kind == "bank" else -account.opening_cents
    return bool(net + opening or pending)


def archive_account(connection, owner: UUID, account_id: UUID, *, archived: bool) -> None:
    lock_owner(connection, owner)
    account = get_account(connection, owner, account_id)
    if account is None:
        raise LedgerError("account_unavailable", 404)
    if account.archived == archived:
        return
    if archived:
        if has_unsettled_balance(connection, owner, account):
            raise LedgerError("account_has_balance" if account.kind == "bank" else "card_has_balance")
        if connection.execute(
            "SELECT 1 FROM balsave.accounts WHERE user_id = %s AND payment_account_id = %s AND archived_at IS NULL LIMIT 1",
            (owner, account_id),
        ).fetchone():
            raise LedgerError("account_used_for_payment")
    elif account.payment_account_id:
        payment_account = get_account(connection, owner, account.payment_account_id)
        if payment_account is None or payment_account.archived:
            connection.execute("UPDATE balsave.accounts SET payment_account_id = NULL WHERE user_id = %s AND id = %s",
                               (owner, account_id))
    connection.execute(
        "UPDATE balsave.accounts SET archived_at = CASE WHEN %s THEN CURRENT_TIMESTAMP ELSE NULL END WHERE user_id = %s AND id = %s",
        (archived, owner, account_id),
    )


def remove_account(connection, owner: UUID, account_id: UUID) -> None:
    receivable_store.lock(connection, owner)
    lock_owner(connection, owner)
    if get_account(connection, owner, account_id) is None:
        raise LedgerError("account_unavailable", 404)

    # A transfer's debit ID identifies both legs, regardless of the selected account.
    entries = connection.execute("""
        WITH movements AS (
            SELECT COALESCE(manual_counterpart_of, id) AS id FROM balsave.transactions
            WHERE user_id = %s AND account_id = %s
        )
        SELECT entry.id, entry.account_id,
            entry.external_id IS NOT NULL OR account.provider IS NOT NULL OR account.currency <> 'BRL'
        FROM balsave.transactions AS entry
        JOIN balsave.accounts AS account ON account.user_id = entry.user_id AND account.id = entry.account_id
        WHERE entry.user_id = %s AND (entry.id IN (SELECT id FROM movements)
            OR entry.manual_counterpart_of IN (SELECT id FROM movements))
    """, (owner, account_id, owner)).fetchall()
    if any(protected for _, _, protected in entries):
        raise LedgerError("account_imported_movement")
    if entries:
        ids = [entry_id for entry_id, _, _ in entries]
        references = [str(entry_id) for entry_id in ids]
        connection.execute("DELETE FROM balsave.transaction_tags WHERE user_id = %s AND entry_id = ANY(%s)", (owner, references))
        connection.execute("DELETE FROM balsave.receivable_receipts WHERE user_id = %s AND (expense_id = ANY(%s) OR credit_id = ANY(%s))",
                           (owner, references, references))
        connection.execute("DELETE FROM balsave.receivable_expectations WHERE user_id = %s AND expense_id = ANY(%s)", (owner, references))
        connection.execute("""DELETE FROM balsave.refunds WHERE user_id = %s
            AND (expense_transaction_id = ANY(%s) OR refund_transaction_id = ANY(%s))""", (owner, ids, ids))
        connection.execute("DELETE FROM balsave.transactions WHERE user_id = %s AND id = ANY(%s)", (owner, ids))

    connection.execute("UPDATE balsave.accounts SET payment_account_id = NULL WHERE user_id = %s AND payment_account_id = %s",
                       (owner, account_id))
    connection.execute("DELETE FROM balsave.accounts WHERE user_id = %s AND id = %s", (owner, account_id))

    for counterpart_id in {source_id for _, source_id, _ in entries} - {account_id}:
        counterpart = get_account(connection, owner, counterpart_id)
        if counterpart and counterpart.archived and has_unsettled_balance(connection, owner, counterpart):
            archive_account(connection, owner, counterpart_id, archived=False)


def get_entry(connection, owner: UUID, entry_id: UUID) -> Entry | None:
    row = connection.execute(f"""SELECT {ENTRY_FIELDS} FROM balsave.transactions
        WHERE user_id = %s AND id = %s AND external_id IS NULL AND currency = 'BRL'
            AND status = 'posted' AND manual_counterpart_of IS NULL""", (owner, entry_id)).fetchone()
    return Entry(*row) if row else None


def save_movement(connection, owner: UUID, entry_id: UUID, *, create: bool, kind: str, account_id: UUID,
                  destination_id: UUID | None, category_id: UUID | None, occurred_on: date,
                  description: str, amount_cents: int) -> None:
    # Acquisition order matches snapshot reads and serializes category archival with assignments.
    receivable_store.lock(connection, owner)
    category_store.lock_owner(connection, owner)
    lock_owner(connection, owner)
    existing = get_entry(connection, owner, entry_id)
    direction = "credit" if kind == "income" else "debit"
    if create and existing:
        original = (existing.account_id, existing.category_id, existing.occurred_on, existing.description,
                    existing.amount_cents, existing.direction, existing.kind)
        if original != (account_id, category_id, occurred_on, description, amount_cents, direction, kind):
            raise LedgerError("create_conflict")
        if destination_id and not connection.execute(
            "SELECT 1 FROM balsave.transactions WHERE user_id = %s AND manual_counterpart_of = %s AND account_id = %s",
            (owner, entry_id, destination_id),
        ).fetchone():
            raise LedgerError("create_conflict")
        return
    if not create:
        if existing is None:
            raise LedgerError("movement_unavailable", 404)
        if existing.kind != kind:
            raise LedgerError("movement_kind_conflict")
        if kind in ("expense", "income"):
            reference = str(entry_id)
            planned, = connection.execute("SELECT COALESCE(sum(amount_cents), 0) FROM balsave.receivable_expectations WHERE user_id = %s AND expense_id = %s", (owner, reference)).fetchone()
            linked = connection.execute("""SELECT expense_id, credit_id, amount_cents FROM balsave.receivable_receipts
                WHERE user_id = %s AND (expense_id = %s OR credit_id = %s)""", (owner, reference, reference)).fetchall()
            if planned > amount_cents or any(credit == reference and amount > amount_cents for _, credit, amount in linked):
                raise LedgerError("movement_has_receivables")
            for expense, credit, _ in linked:
                other_id = credit if expense == reference else expense
                if "." in other_id and occurred_on != existing.occurred_on:
                    raise LedgerError("movement_has_receivables")
                if "." not in other_id:
                    other = get_entry(connection, owner, UUID(other_id))
                    if other and ((expense == reference and occurred_on > other.occurred_on)
                                  or (credit == reference and occurred_on < other.occurred_on)):
                        raise LedgerError("movement_has_receivables")
        active_account(connection, owner, existing.account_id)
        if kind == "transfer":
            counterpart = connection.execute(
                "SELECT account_id FROM balsave.transactions WHERE user_id = %s AND manual_counterpart_of = %s",
                (owner, entry_id),
            ).fetchone()
            if not counterpart:
                raise LedgerError("movement_unavailable", 404)
            active_account(connection, owner, counterpart[0])

    account = active_account(connection, owner, account_id)
    if account.kind == "credit_card" and kind != "expense":
        raise LedgerError("invalid_movement_account", 422)
    if account.opening_on and occurred_on < account.opening_on:
        raise LedgerError("movement_before_opening", 422)
    destination = active_account(connection, owner, destination_id) if destination_id else None
    if destination and destination.opening_on and occurred_on < destination.opening_on:
        raise LedgerError("movement_before_opening", 422)
    if category_id and (not existing or category_id != existing.category_id):
        if not connection.execute(
            "SELECT 1 FROM balsave.categories WHERE user_id = %s AND id = %s AND archived_at IS NULL", (owner, category_id),
        ).fetchone():
            raise LedgerError("category_unavailable", 404)

    invoice_due = None
    if account.closing_day is not None and account.due_day is not None:
        if existing and existing.invoice_due_on and existing.account_id == account_id and existing.occurred_on == occurred_on:
            invoice_due = existing.invoice_due_on
        else:
            invoice_due = manual_finance.invoice_due_on(occurred_on, account.closing_day, account.due_day)
    movement = (account_id, category_id, occurred_on, description, amount_cents, direction, invoice_due)
    if create:
        row = connection.execute(
            """INSERT INTO balsave.transactions (user_id, id, kind, currency, status,
                account_id, category_id, occurred_on, description, amount, direction, invoice_due_on)
            VALUES (%s, %s, %s, 'BRL', 'posted', %s, %s, %s, %s, %s::numeric / 100, %s, %s)
            ON CONFLICT (id) DO NOTHING RETURNING id""", (owner, entry_id, kind, *movement),
        ).fetchone()
        if row is None:
            raise LedgerError("movement_unavailable", 404)
    else:
        connection.execute(
            """UPDATE balsave.transactions SET account_id = %s, category_id = %s, occurred_on = %s,
                category_unclassified = CASE WHEN category_id IS DISTINCT FROM %s THEN false ELSE category_unclassified END,
                description = %s, amount = %s::numeric / 100, direction = %s, invoice_due_on = %s, updated_at = CURRENT_TIMESTAMP
            WHERE user_id = %s AND id = %s""", (account_id, category_id, occurred_on, category_id, description,
                                                 amount_cents, direction, invoice_due, owner, entry_id),
        )
    if destination:
        connection.execute(
            """INSERT INTO balsave.transactions (user_id, manual_counterpart_of, account_id, occurred_on, description, amount,
                kind, currency, status, direction)
            VALUES (%s, %s, %s, %s, %s, %s::numeric / 100, 'transfer', 'BRL', 'posted', 'credit')
            ON CONFLICT (user_id, manual_counterpart_of) DO UPDATE SET
                account_id = EXCLUDED.account_id, occurred_on = EXCLUDED.occurred_on, description = EXCLUDED.description,
                amount = EXCLUDED.amount, updated_at = CURRENT_TIMESTAMP""", (owner, entry_id, destination.id, occurred_on, description, amount_cents),
        )
    check_total(connection, owner)
