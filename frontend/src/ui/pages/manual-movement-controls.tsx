"use client";

import Link from "next/link";
import { useState } from "react";
import { saveManualMovement } from "../../components/preview/manual-actions";
import { cardLabel } from "../../data/financial-data";
import { useFinancialReports } from "../../data/financial-reports";
import type { Transaction } from "../../lib/finance";
import { decimalInput, ManualDialog } from "./manual-dialog";
import styles from "./manual-ledger.module.css";

type Kind = "expense" | "income" | "transfer";
type Defaults = { kind?: Kind; account?: string | null; destination?: string; amountCents?: number; description?: string };

export function ManualMovementAction({ transaction, defaults = {}, label }: {
  transaction?: Transaction;
  defaults?: Defaults;
  label?: string;
}) {
  const { manualLedgerAvailable, accounts, cards, reportedTransactions } = useFinancialReports();
  const [id, setId] = useState("");
  if (!manualLedgerAvailable) return null;

  const primary = transaction && reportedTransactions.find(entry => entry.id === transaction.manualId);
  const activeAccounts = [...accounts, ...cards].filter(account => account.manual);
  const canEdit = primary && activeAccounts.some(account => account.id === (primary.accountId ?? primary.cardId))
    && (primary.kind !== "transfer" || activeAccounts.some(account => account.id === primary.transferAccountId));
  if (transaction && !canEdit) return null;
  const action = label ?? (transaction ? "Editar lançamento" : "Novo lançamento");

  return <>
    <button type="button" className={`report-button${transaction ? "" : ` ${styles.primary}`}`}
      onClick={() => setId(primary?.id ?? crypto.randomUUID())}>{action}</button>
    {id && (activeAccounts.length ? <MovementForm title={action} id={id} transaction={primary || undefined} defaults={defaults}
      onClose={() => setId("")} /> : (
      <p className="report-muted" role="status">Para registrar um lançamento, <Link className="report-link" href="/contas">cadastre uma conta manual</Link> ou <Link className="report-link" href="/cartoes">um cartão manual</Link>.</p>
    ))}
  </>;
}

function MovementForm({ title, id, transaction, defaults, onClose }: {
  title: string;
  id: string;
  transaction?: Transaction;
  defaults: Defaults;
  onClose: () => void;
}) {
  const { accounts, cards, categories = [], asOf } = useFinancialReports();
  const [kind, setKind] = useState<Kind>(transaction?.kind === "transfer" || transaction?.kind === "income" ? transaction.kind : defaults.kind ?? "expense");
  const [accountId, setAccountId] = useState(transaction?.accountId ?? transaction?.cardId ?? defaults.account ?? "");
  const [destinationId, setDestinationId] = useState(transaction?.transferAccountId ?? defaults.destination ?? "");
  const bankOptions = accounts.filter(account => account.manual).map(({ id, name }) => ({ id, name }));
  const cardOptions = cards.filter(card => card.manual).map(card => ({ id: card.id, name: cardLabel(card) }));
  const sources = kind === "expense" ? [...bankOptions, ...cardOptions] : bankOptions;
  const currentCategory = transaction?.kind === "expense" && transaction.categorySource === "manual" ? transaction.categoryId : undefined;
  const cardPayment = kind === "transfer" && cardOptions.some(card => card.id === destinationId);
  const fixedCard = !transaction && defaults.kind === "expense" && cardOptions.find(card => card.id === defaults.account);
  const fixedDestination = !transaction && defaults.kind === "transfer" && cardOptions.find(card => card.id === defaults.destination);

  return <ManualDialog title={title} action={saveManualMovement} onClose={onClose}
    successMessage={fixedDestination ? "Pagamento registrado." : "Lançamento salvo."}>
    <input type="hidden" name="id" value={id} />
    <input type="hidden" name="create" value={String(!transaction)} />
    <div className={styles.fields}>
      {transaction || fixedCard || fixedDestination ? <input type="hidden" name="kind" value={kind} /> : (
        <label className="report-field">Tipo
          <select name="kind" value={kind} onChange={event => {
            const next = event.target.value as Kind;
            if (next !== "expense" && !bankOptions.some(account => account.id === accountId)) setAccountId("");
            setKind(next);
          }}>
            <option value="expense">Despesa</option>
            <option value="income">Receita</option>
            <option value="transfer">Transferência</option>
          </select>
        </label>
      )}
      {fixedCard ? <div className="report-field">Cartão<strong>{fixedCard.name}</strong><input type="hidden" name="accountId" value={fixedCard.id} /></div> : (
        <label className="report-field">{kind === "transfer" ? "Conta de origem" : kind === "income" ? "Conta" : "Conta ou cartão"}
          <select name="accountId" value={accountId} required onChange={event => {
            if (event.target.value === destinationId) setDestinationId("");
            setAccountId(event.target.value);
          }}>
            <option value="">Selecionar</option>
            {sources.map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
          </select>
        </label>
      )}
      {fixedDestination ? <div className="report-field">Cartão<strong>{fixedDestination.name}</strong>
        <input type="hidden" name="destinationId" value={fixedDestination.id} /></div> : kind === "transfer" && <label className="report-field">Conta ou cartão de destino
        <select name="destinationId" value={destinationId} required onChange={event => setDestinationId(event.target.value)}>
          <option value="">Selecionar</option>
          {[...bankOptions, ...cardOptions].filter(account => account.id !== accountId)
            .map(account => <option key={account.id} value={account.id}>{account.name}</option>)}
        </select>
      </label>}
      <label className="report-field">Valor (R$)<input name="amount" inputMode="decimal" maxLength={16}
        defaultValue={decimalInput(transaction?.amountCents ?? defaults.amountCents)} required /></label>
      <label className="report-field">Data<input name="occurredOn" type="date" min="1900-01-01" max={asOf}
        defaultValue={transaction?.date ?? asOf} required /></label>
      <label className={`report-field ${styles.full}`}>Descrição<input name="description" maxLength={150}
        defaultValue={transaction?.name ?? defaults.description} required /></label>
      {kind === "expense" && <label className="report-field">Categoria (opcional)
        <select name="categoryId" defaultValue={currentCategory ?? ""}>
          <option value="">Usar classificação automática</option>
          {categories.filter(category => (!category.archived && category.code !== "uncategorized") || category.id === currentCategory)
            .map(category => <option key={category.id} value={category.id}>{category.name}</option>)}
        </select>
      </label>}
    </div>
    {sources.length === 0 && <p className="report-muted"><Link className="report-link" href="/contas">Cadastre uma conta manual</Link> para registrar esta movimentação.</p>}
    {cardPayment && <p className="report-muted">O pagamento reduz o saldo da conta de origem e o valor em aberto no cartão.</p>}
  </ManualDialog>;
}
