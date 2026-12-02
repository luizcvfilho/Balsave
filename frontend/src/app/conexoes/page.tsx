import Link from "next/link";
import { connection } from "next/server";
import { SectionCard } from "../../components/cards/section-card";
import { PageHeading, ReportNavigation } from "../../components/details/report-layout";
import { ConnectButton } from "../../components/preview/connect-button";
import { authEnabled, financialRequest, sessionView } from "../../data/session";

export default async function Page() {
  await connection();
  const configured = authEnabled();
  const { status } = await sessionView();
  const response = status === "active" ? await financialRequest("manual-status") : undefined;
  const manualStatus: { hasManualAccounts: boolean } | undefined = response?.ok ? await response.json() : undefined;

  return (
    <main className="balsave-shell report-layout">
      <PageHeading title="Conexões" description="Acompanhe as instituições conectadas pelo Open Finance." />
      <ReportNavigation label="Detalhes de contas" options={[
        { label: "Contas", href: "/contas", active: false },
        { label: "Evolução", href: "/contas?aba=evolucao", active: false },
        { label: "Cartões", href: "/cartoes", active: false },
        { label: "Conexões", href: "/conexoes", active: true },
      ]} />
      <SectionCard id="conexoes" className="report-narrow" title="Conexões bancárias">
        {manualStatus?.hasManualAccounts && <p className="report-muted">Se você já cadastrou a mesma conta ou cartão manualmente, conectá-lo também pode duplicar saldos e lançamentos.</p>}
        {status === "active" && <ConnectButton />}
        {status === "unavailable" && <p className="report-muted">Não foi possível verificar sua sessão. Recarregue a página e tente novamente.</p>}
        {status === "anonymous" && (configured ? (
          <>
            <p className="report-muted">Acesse sua conta para conectar seus bancos.</p>
            <Link className="report-link report-action" href="/acesso">Acessar minha conta</Link>
          </>
        ) : <p className="report-muted">Ative o acesso por conta na configuração do Balsave para conectar seus bancos.</p>)}
      </SectionCard>
    </main>
  );
}
