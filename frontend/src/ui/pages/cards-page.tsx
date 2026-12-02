"use client";

import Link from "next/link";
import { BreakdownList } from "../../components/cards/breakdown-list";
import { SectionCard } from "../../components/cards/section-card";
import { ReportLayout, ReportNavigation } from "../../components/details/report-layout";
import { ReportMetrics } from "../../components/details/report-metrics";
import { useReportQuery } from "../../components/details/report-query";
import { orderedTransactions, TransactionTable } from "../../components/details/transaction-table";
import { cardLabel, type ReportCard } from "../../data/financial-data";
import { useFinancialReports } from "../../data/financial-reports";
import { summarizeCards } from "../../lib/finance";
import { formatAvailableMoney, formatDate, formatMoney, formatMonth } from "../../lib/format";
import { reportHref } from "../../lib/report-links";
import { AccountOrigin, AddManualAccount, ManageManualAccount } from "./manual-account-controls";
import { ManualMovementAction } from "./manual-movement-controls";

function limitMetrics({ limitCents, usedCents, availableCents }: Pick<ReportCard, "limitCents" | "usedCents" | "availableCents">) {
  const available = availableCents ?? (limitCents === null || usedCents === null ? null : limitCents - usedCents);
  return [
    { label: "Limite total", value: formatAvailableMoney(limitCents) },
    { label: "Limite usado", value: formatAvailableMoney(usedCents) },
    { label: "Limite disponível", value: formatAvailableMoney(available) },
  ];
}

export function CardsPage() {
  const { params, href } = useReportQuery();
  const { asOf, cards, archivedCards, live, reportedTransactions } = useFinancialReports();
  const totals = summarizeCards(cards);
  const activeCard = [...cards, ...archivedCards].find(card => card.id === params.get("cartao"));
  const dashboardMonth = params.get("painelMes");
  const cardEntries = activeCard ? reportedTransactions.filter(transaction => transaction.cardId === activeCard.id) : [];
  const openInvoice = activeCard?.openInvoice;
  const charges = openInvoice ? cardEntries.filter(transaction =>
    transaction.kind === "expense" && openInvoice.transactionIds.includes(transaction.id),
  ) : [];
  const invoice = openInvoice?.totalCents ?? charges.reduce((sum, charge) => sum + charge.amountCents, 0);

  return (
    <ReportLayout title="Cartões" description="Consulte seus limites e acompanhe as faturas." dashboardMonth={dashboardMonth}
      controls={<AddManualAccount kind="credit_card" />}>
      <ReportNavigation label="Detalhes de contas" options={[
        { label: "Contas", href: reportHref("/contas", { painelMes: dashboardMonth ?? undefined }), active: false },
        { label: "Evolução", href: reportHref("/contas", { painelMes: dashboardMonth ?? undefined, aba: "evolucao" }), active: false },
        { label: "Cartões", href: href({}), active: true },
        { label: "Conexões", href: "/conexoes", active: false },
      ]} />
      <SectionCard id="limites" title="Limites dos cartões">
        {cards.length ? <ReportMetrics items={limitMetrics(totals)} /> : (
          <p className="report-muted">Nenhum cartão em reais disponível.</p>
        )}
        {/* biome-ignore lint/a11y/noRedundantRoles: Safari can omit the list role when markers are hidden. */}
        <ul className="report-list" role="list">
          {cards.map(card => (
            <li key={card.id} className="report-list-item">
              <Link className="report-link report-action" href={`${href({ cartao: card.id })}#fatura`} aria-current={activeCard?.id === card.id ? "true" : undefined}>
                {cardLabel(card)}
              </Link>
              <AccountOrigin manual={Boolean(card.manual)} />
              <ReportMetrics items={limitMetrics(card)} />
            </li>
          ))}
        </ul>
      </SectionCard>
      {archivedCards.length > 0 && <SectionCard id="cartoes-arquivados" title="Cartões arquivados">
        <BreakdownList rows={archivedCards.map(card => ({ key: card.id, label: <Link className="report-link report-action"
          href={`${href({ cartao: card.id })}#fatura`} aria-current={activeCard?.id === card.id ? "true" : undefined}>{cardLabel(card)}</Link>,
        value: <AccountOrigin manual /> }))} />
      </SectionCard>}
      {activeCard?.manual && <SectionCard id="cartao-manual" title="Detalhes do cartão" description={cardLabel(activeCard)}>
        <ReportMetrics items={[
          { label: "Dia de fechamento", value: activeCard.manual.closingDay ?? "Indisponível" },
          { label: "Dia de vencimento", value: activeCard.manual.dueDay ?? "Indisponível" },
          ...limitMetrics(activeCard),
        ]} />
        <div className="report-filters">
          {!activeCard.manual.archived && <ManualMovementAction key={`purchase-${activeCard.id}`} label="Registrar compra" defaults={{ kind: "expense", account: activeCard.id }} />}
          <ManageManualAccount key={activeCard.id} record={activeCard} kind="credit_card" />
        </div>
      </SectionCard>}
      {activeCard && openInvoice && (
        <SectionCard id="fatura" title={activeCard.manual ? "Próxima fatura a pagar" : "Fatura aberta"} description={cardLabel(activeCard)}>
          <ReportMetrics items={[
            { label: activeCard.manual ? "Valor em aberto" : "Total da fatura aberta", value: formatMoney(invoice) },
            { label: "Vencimento", value: formatDate(openInvoice.dueDate) },
          ]} />
          {activeCard.manual && !activeCard.manual.archived && <ManualMovementAction key={`payment-${activeCard.id}`} label="Registrar pagamento"
            defaults={{ kind: "transfer", account: activeCard.manual.paymentAccountId, destination: activeCard.id,
              amountCents: invoice, description: `Pagamento de fatura · ${activeCard.name}` }} />}
          <TransactionTable
            label="Compras da fatura aberta"
            rows={orderedTransactions(charges.map(transaction => ({ transaction })))}
            getHref={id => reportHref("/lancamentos", { painelMes: dashboardMonth ?? undefined, lancamento: id })}
            empty="Nenhuma compra nesta fatura."
          />
        </SectionCard>
      )}
      {activeCard && live && (
        <SectionCard id={openInvoice ? "lancamentos-cartao" : "fatura"} title="Lançamentos do cartão" description={cardLabel(activeCard)}>
          {!openInvoice && <p className="report-muted">{activeCard.manual ? "Nenhuma fatura em aberto." : "O total da fatura aberta está indisponível nesta consulta."}</p>}
          <TransactionTable
            label="Lançamentos do cartão até a data da consulta"
            rows={orderedTransactions(cardEntries.map(transaction => ({ transaction })))}
            getHref={id => reportHref("/lancamentos", { painelMes: dashboardMonth ?? undefined, lancamento: id })}
          />
        </SectionCard>
      )}
      {activeCard && (
        <SectionCard id="parcelas" title="Parcelas previstas" description="Datas e valores estimados a partir da última parcela registrada de cada compra.">
          {activeCard.installments.length > 0 ? (
            <BreakdownList rows={activeCard.installments.map(installment => ({
              key: installment.id,
              label: `${formatMonth(installment.date.slice(0, 7))} · ${installment.name} · ${installment.number}/${installment.count}${installment.date <= asOf ? " · Aguardando lançamento" : ""}`,
              value: formatMoney(installment.amountCents),
            }))} />
          ) : <p className="report-muted">Nenhuma parcela prevista.</p>}
        </SectionCard>
      )}
    </ReportLayout>
  );
}
