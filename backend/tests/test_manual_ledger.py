"""Verify exact local balances, invoice dates, and authenticated ledger persistence."""

import os
from datetime import date
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import UUID, uuid4

import psycopg

from app import database, pluggy, pluggy_preview
from app.manual_finance import invoice_due_on
from tests.test_category_api import INTERNAL_SECRET, asgi_request


DATABASE_URL = os.getenv("BALSAVE_TEST_DATABASE_URL")


class ManualFinanceTests(TestCase):
    def test_invoice_dates_respect_closing_day_and_short_months(self):
        self.assertEqual(invoice_due_on(date(2024, 2, 29), 31, 10), date(2024, 3, 10))
        self.assertEqual(invoice_due_on(date(2024, 2, 20), 19, 31), date(2024, 3, 31))
        self.assertEqual(invoice_due_on(date(2025, 12, 21), 20, 10), date(2026, 2, 10))
        self.assertEqual(invoice_due_on(date(2026, 2, 28), 29, 31), date(2026, 2, 28))


@skipUnless(DATABASE_URL, "Set BALSAVE_TEST_DATABASE_URL to a migrated isolated database.")
class ManualLedgerTests(TestCase):
    def setUp(self):
        self.users = []
        self.addCleanup(self.clean_users)
        env = patch.dict(os.environ, {"BALSAVE_AUTH_SECRET": INTERNAL_SECRET})
        connection = patch.object(database, "connect", side_effect=self.app_connection)
        for mock in (env, connection):
            mock.start()
            self.addCleanup(mock.stop)
        self.owner, self.token = self.make_session()
        self.other_owner, self.other_token = self.make_session()

    def make_session(self):
        with psycopg.connect(DATABASE_URL) as connection:
            user, owner = connection.execute(
                'INSERT INTO balsave_identity."user" (name, email) VALUES (%s, %s) RETURNING id, owner_id',
                ("Manual ledger test", f"{uuid4().hex}@ledger.test"),
            ).fetchone()
            token, = connection.execute(
                'INSERT INTO balsave_identity.session ("userId", token, "expiresAt") VALUES (%s, %s, now() + interval \'1 hour\') RETURNING id',
                (user, uuid4().hex),
            ).fetchone()
        self.users.append(owner)
        return owner, token

    def app_connection(self):
        connection = psycopg.connect(DATABASE_URL)
        connection.execute("SET ROLE balsave_app")
        return connection

    def clean_users(self):
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute("DELETE FROM balsave.receivable_receipts WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.receivable_expectations WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.transaction_tags WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.tags WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.category_rules WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.transactions WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.accounts WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.pluggy_connections WHERE user_id = ANY(%s)", (self.users,))
            connection.execute("DELETE FROM balsave.categories WHERE user_id = ANY(%s)", (self.users,))
            connection.execute('DELETE FROM balsave_identity."user" WHERE owner_id = ANY(%s)', (self.users,))
            connection.execute("DELETE FROM balsave.users WHERE id = ANY(%s)", (self.users,))

    def request(self, path, payload=None, token=None):
        token = self.token if token is None else token
        return asgi_request("GET" if payload is None else "POST", f"pluggy/{path}", payload,
                            authorization=f"Bearer {token}" if token else "")

    def save(self, path, payload, token=None):
        status, result = self.request(path, payload, token)
        self.assertEqual(status, 200, result)
        return result["id"]

    def snapshot(self, token=None):
        status, result = self.request("snapshot", token=token)
        self.assertEqual(status, 200, result)
        return result["data"]

    def account(self, name, cents=0, token=None, **fields):
        return self.save("manual-account", {
            "id": str(uuid4()), "create": True, "kind": "bank", "name": name,
            "openingCents": cents, "openingOn": "2024-01-01", **fields,
        }, token)

    def movement(self, account_id, kind, cents, when="2024-01-02", **fields):
        return {"id": str(uuid4()), "create": True, "accountId": account_id, "kind": kind,
                "amountCents": cents, "occurredOn": when, "description": "Test movement", **fields}

    def test_opening_balance_transfer_and_archive_preserve_history_on_new_connections(self):
        bank = self.account("Carteira", 10_025)
        reserve = self.account("Reserva")
        self.assertEqual(self.snapshot()["transactions"], [])
        self.save("manual-movement", self.movement(bank, "income", 1_005))
        transfer = self.movement(bank, "transfer", 11_030, destinationId=reserve)
        self.save("manual-movement", transfer)
        self.save("manual-movement", transfer)
        data = self.snapshot()
        by_id = {row["id"]: row for row in data["accounts"]}
        self.assertEqual(by_id[bank]["balanceCents"], 0)
        self.assertEqual(by_id[reserve]["balanceCents"], 11_030)
        legs = [row for row in data["transactions"] if row["kind"] == "transfer"]
        self.assertEqual({leg["balanceImpactCents"] for leg in legs}, {-11_030, 11_030})
        self.assertEqual({leg["manualId"] for leg in legs}, {transfer["id"]})
        self.assertEqual({leg["counterpartId"] for leg in legs}, {leg["id"] for leg in legs})
        self.assertEqual(self.request("manual-account-archive", {"id": reserve, "archived": True})[1]["detail"], "account_has_balance")
        self.save("manual-account-archive", {"id": bank, "archived": True})

        pluggy_preview.snapshot_cache.clear()
        data = self.snapshot()
        self.assertEqual([row["id"] for row in data["accounts"]], [reserve])
        self.assertEqual([row["id"] for row in data["archivedAccounts"]], [bank])
        self.assertEqual(len(data["transactions"]), 3)
        self.assertEqual(data["manualBalanceSnapshots"][0]["month"], "2024-01")
        self.assertEqual(sum(row["balanceCents"] for row in data["manualBalanceSnapshots"][0]["accounts"]), 11_030)
        self.assertEqual(self.request("manual-movement", {**transfer, "create": False})[1]["detail"], "account_archived")
        self.save("manual-account-archive", {"id": bank, "archived": False})
        self.save("manual-movement", {**transfer, "create": False, "amountCents": 10_000})
        edited = self.snapshot()
        self.assertEqual({row["balanceCents"] for row in edited["accounts"]}, {1_030, 10_000})
        self.assertEqual({row["id"] for row in edited["transactions"] if row["kind"] == "transfer"}, {leg["id"] for leg in legs})
        account_edit = {"id": bank, "create": False, "kind": "bank", "name": "Carteira editada",
                        "openingCents": 5_025, "openingOn": "2024-01-01"}
        self.assertEqual(self.request("manual-account", {**account_edit, "openingOn": "2024-01-03"})[1]["detail"],
                         "opening_after_movement")
        self.save("manual-account", account_edit)
        updated_bank = next(row for row in self.snapshot()["accounts"] if row["id"] == bank)
        self.assertEqual((updated_bank["name"], updated_bank["balanceCents"]), ("Carteira editada", -3_970))

    def test_invoice_allocates_payments_without_recording_another_expense(self):
        bank = self.account("Conta de pagamento", 25_000)
        card = self.account("Cartão", 1_000, kind="credit_card", limitCents=20_000, closingDay=20, dueDay=8, paymentAccountId=bank)
        first = self.save("manual-movement", self.movement(card, "expense", 3_000, "2024-01-20"))
        second = self.save("manual-movement", self.movement(card, "expense", 2_000, "2024-01-21"))
        self.assertEqual(self.request("manual-account-archive", {"id": card, "archived": True})[1]["detail"], "card_has_balance")
        self.save("manual-movement", self.movement(bank, "transfer", 2_500, "2024-02-01", destinationId=card))
        data = self.snapshot()
        self.assertEqual(data["cards"][0]["usedCents"], 3_500)
        self.assertEqual(data["cards"][0]["openInvoice"], {"dueDate": "2024-02-08", "totalCents": 1_500, "transactionIds": [first]})
        self.assertEqual(data["accounts"][0]["balanceCents"], 22_500)
        self.assertEqual(sum(row["amountCents"] for row in data["transactions"] if row["kind"] == "expense"), 5_000)
        self.save("manual-movement", self.movement(bank, "transfer", 1_500, "2024-02-08", destinationId=card))
        self.assertEqual(self.snapshot()["cards"][0]["openInvoice"]["transactionIds"], [second])
        self.save("manual-movement", self.movement(bank, "transfer", 2_000, "2024-03-08", destinationId=card))
        self.save("manual-account-archive", {"id": card, "archived": True})
        self.assertIsNone(self.snapshot()["archivedCards"][0]["openInvoice"])

    def test_local_ledger_remains_visible_when_provider_is_unavailable(self):
        account = self.account("Conta local", 10_000)
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute("INSERT INTO balsave.pluggy_connections (user_id, item_id) VALUES (%s, %s)", (self.owner, uuid4()))
        with patch.object(pluggy_preview, "api_key", side_effect=pluggy.PluggyError("Test provider unavailable")):
            data = self.snapshot()
        self.assertTrue(data["manualLedgerAvailable"])
        self.assertEqual(data["failedConnections"], 1)
        self.assertEqual(data["accounts"][0]["id"], account)

    def test_manual_category_rules_choices_and_owner_isolation(self):
        bank = self.account("Conta", 10_000)
        transaction = self.save("manual-movement", self.movement(bank, "expense", 500))
        entry = self.snapshot()["transactions"][0]
        self.assertEqual((entry["categoryKey"], entry["categorySource"]), ("uncategorized", "unclassified"))
        _, category = self.request("category-create", {"name": "Mercado"})
        category_id = category["category"]["id"]
        _, foreign = self.request("category-create", {"name": "Outra"}, self.other_token)
        self.assertEqual(self.request("transaction-category", {"entryId": transaction, "categoryId": foreign["category"]["id"]})[0], 404)
        self.assertEqual(self.request("transaction-category", {"entryId": transaction, "categoryId": category_id}, self.other_token)[0], 404)
        draft = {"categoryId": category_id, "description": "Test movement", "accountId": bank, "applyToHistory": True}
        status, result = self.request("category-rule-preview", draft)
        self.assertEqual(status, 200, result)
        self.assertEqual(result["preview"]["affectedCount"], 1)
        status, result = self.request("category-rule-save", {**draft, "previewFingerprint": result["preview"]["fingerprint"]})
        self.assertEqual(status, 200, result)
        entry = self.snapshot()["transactions"][0]
        self.assertEqual((entry["category"], entry["categorySource"]), ("Mercado", "rule"))
        self.assertEqual(self.request("transaction-category", {"entryId": transaction, "categoryId": category_id})[0], 200)
        self.assertEqual(self.snapshot()["transactions"][0]["categorySource"], "manual")
        _, preview = self.request("category-rule-preview", draft)
        self.assertEqual(preview["preview"]["manualCount"], 1)
        self.request("category-update", {"categoryId": category_id, "name": "Alimentos", "archived": True})
        entry = self.snapshot()["transactions"][0]
        self.assertEqual((entry["category"], entry["amountCents"], entry["kind"]), ("Alimentos", 500, "expense"))
        self.assertEqual(self.snapshot()["accounts"][0]["balanceCents"], 9_500)
        self.request("category-update", {"categoryId": category_id, "archived": False})
        self.request("transaction-category", {"entryId": transaction, "categoryId": None, "unclassified": True})
        self.assertEqual(self.snapshot()["transactions"][0]["categorySource"], "manual")
        self.assertEqual(self.snapshot()["transactions"][0]["categoryKey"], "uncategorized")
        self.request("transaction-category", {"entryId": transaction, "categoryId": None})
        self.assertEqual(self.snapshot()["transactions"][0]["categorySource"], "rule")

    def test_manual_tags_receivable_and_removal(self):
        bank = self.account("Conta", 10_000)
        expense = self.movement(bank, "expense", 2_000, "2024-01-02")
        income = self.movement(bank, "income", 800, "2024-01-03")
        self.save("manual-movement", expense)
        self.save("manual-movement", income)
        _, result = self.request("tag-create", {"name": "Viagem"})
        tag_id = result["tag"]["id"]
        self.assertEqual(self.request("transaction-tags", {"entryId": expense["id"], "tagIds": [tag_id]})[0], 200)
        self.assertEqual(self.request("transaction-tags", {"entryId": expense["id"], "tagIds": [tag_id]}, self.other_token)[0], 404)
        expectation = str(uuid4())
        plan = {"expenseId": expense["id"], "expectations": [{"id": expectation, "name": "Ana", "amountCents": 800}]}
        self.assertEqual(self.request("receivable-plan", plan)[0], 200)
        link = {"expenseId": expense["id"], "creditId": income["id"], "expectationId": expectation, "amountCents": 800}
        self.assertEqual(self.request("receivable-link", link, self.other_token)[0], 404)
        self.assertEqual(self.request("receivable-link", link)[0], 200)
        data = self.snapshot()
        entries = {entry["id"]: entry for entry in data["transactions"]}
        self.assertEqual(entries[expense["id"]]["tagIds"], [tag_id])
        self.assertEqual(entries[income["id"]]["kind"], "income")
        self.assertTrue(entries[income["id"]]["receivableEligible"])
        self.assertEqual(data["receivableGroups"][0]["receipts"][0]["amountCents"], 800)
        self.assertEqual(self.request("manual-movement", {**income, "create": False, "amountCents": 100})[0], 409)
        self.assertEqual(self.request("manual-movement", {**income, "create": False, "occurredOn": "2024-01-01"})[0], 409)
        self.save("manual-account-remove", {"id": bank})
        self.assertEqual(self.snapshot()["receivableGroups"], [])
        self.assertEqual(self.request("tags")[1]["usageByTag"][tag_id], 0)

    def test_removing_an_archived_card_removes_both_payment_legs_and_reactivates_the_bank(self):
        bank = self.account("Conta de pagamento", 3_000)
        reserve = self.account("Reserva")
        card = self.account("Cartão", kind="credit_card", closingDay=20, dueDay=8, paymentAccountId=bank)
        self.save("manual-movement", self.movement(card, "expense", 3_000))
        self.save("manual-movement", self.movement(bank, "transfer", 3_000, destinationId=card))
        retained = self.save("manual-movement", self.movement(reserve, "income", 2_000))
        self.save("manual-account-archive", {"id": card, "archived": True})
        self.save("manual-account-archive", {"id": bank, "archived": True})

        self.save("manual-account-remove", {"id": card})

        data = self.snapshot()
        self.assertEqual(data["archivedCards"], [])
        self.assertEqual(data["archivedAccounts"], [])
        self.assertEqual({row["id"]: row["balanceCents"] for row in data["accounts"]}, {bank: 3_000, reserve: 2_000})
        self.assertEqual([entry["id"] for entry in data["transactions"]], [retained])
        self.assertEqual(self.request("manual-account-remove", {"id": card})[0], 404)

    def test_removing_a_bank_clears_card_payment_preferences_and_reopens_the_paid_amount(self):
        bank = self.account("Conta de pagamento", 10_000)
        card = self.account("Cartão", kind="credit_card", closingDay=20, dueDay=8, paymentAccountId=bank)
        expense = self.save("manual-movement", self.movement(card, "expense", 3_000))
        self.save("manual-movement", self.movement(bank, "transfer", 1_000, destinationId=card))
        self.assertEqual(self.snapshot()["cards"][0]["openInvoice"]["totalCents"], 2_000)

        self.save("manual-account-remove", {"id": bank})

        data = self.snapshot()
        self.assertEqual(data["accounts"], [])
        self.assertEqual([entry["id"] for entry in data["transactions"]], [expense])
        self.assertIsNone(data["cards"][0]["manual"]["paymentAccountId"])
        self.assertEqual(data["cards"][0]["openInvoice"]["totalCents"], 3_000)

    def test_only_authenticated_owners_can_remove_manual_accounts(self):
        own = self.account("Minha conta", 1_000)
        foreign = self.account("Conta de outro usuário", token=self.other_token)
        with self.app_connection() as connection:
            imported, = connection.execute("""INSERT INTO balsave.accounts (user_id, kind, name, currency, provider, external_id)
                VALUES (%s, 'bank', 'Imported', 'BRL', 'pluggy', %s) RETURNING id""", (self.owner, str(uuid4()))).fetchone()
        self.assertEqual(self.request("manual-account-remove", {"id": own}, token="")[0], 401)
        self.assertEqual(self.request("manual-account-remove", {"id": foreign})[0], 404)
        self.assertEqual(self.request("manual-account-remove", {"id": str(imported)})[0], 404)

        self.save("manual-account-remove", {"id": own})

        self.assertEqual(self.snapshot()["accounts"], [])
        self.assertEqual([account["id"] for account in self.snapshot(self.other_token)["accounts"]], [foreign])
        with self.app_connection() as connection:
            self.assertIsNotNone(connection.execute("SELECT id FROM balsave.accounts WHERE id = %s", (imported,)).fetchone())

    def test_cross_owner_references_are_rejected_at_api_and_database(self):
        own = self.account("Minha conta")
        foreign = self.account("Conta de outro usuário", token=self.other_token)
        payload = self.movement(own, "transfer", 100, destinationId=foreign)
        self.assertEqual(self.request("manual-movement", payload, token="")[0], 401)
        self.assertEqual(self.request("manual-movement", payload)[0], 404)
        self.assertEqual(self.request("manual-account-archive", {"id": foreign, "archived": True})[0], 404)
        card = {"id": str(uuid4()), "create": True, "kind": "credit_card", "name": "Cartão", "openingCents": 0,
                "openingOn": "2024-01-01", "closingDay": 25, "dueDay": 6, "paymentAccountId": foreign}
        self.assertEqual(self.request("manual-account", card)[0], 404)
        self.assertEqual(self.snapshot()["transactions"], [])
        self.assertEqual([account["id"] for account in self.snapshot()["accounts"]], [own])
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), self.app_connection() as connection:
            connection.execute("""INSERT INTO balsave.accounts (user_id, kind, name, currency, payment_account_id)
                VALUES (%s, 'credit_card', 'Cross-owner test', 'BRL', %s)""", (self.owner, UUID(foreign)))
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), self.app_connection() as connection:
            connection.execute("""INSERT INTO balsave.transactions (user_id, account_id, occurred_on, description, amount, currency,
                direction, status, kind) VALUES (%s, %s, '2024-01-02', 'Cross-owner test', 1, 'BRL', 'debit', 'posted', 'expense')""",
                (self.owner, UUID(foreign)))
