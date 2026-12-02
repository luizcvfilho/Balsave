"use server";

import { revalidatePath } from "next/cache";
import { financialRequest } from "../../data/session";
import { parseAmount } from "../../lib/format";

type Result = { ok: true; id: string } | { ok: false; message: string };
type Path = "manual-account" | "manual-account-archive" | "manual-account-remove" | "manual-movement";

const validationMessages: Record<string, string> = {
  account_archived: "Uma das contas selecionadas está arquivada. Escolha uma conta ativa.",
  account_has_balance: "Zere o saldo e resolva as movimentações pendentes para arquivar esta conta.",
  card_has_balance: "Resolva o saldo do cartão e as movimentações pendentes antes de arquivá-lo.",
  account_used_for_payment: "Altere a conta de pagamento dos cartões vinculados antes de arquivar.",
  account_imported_movement: "O cadastro tem movimentações vinculadas ao Open Finance. Revise esses vínculos antes de remover.",
  category_unavailable: "A categoria selecionada está indisponível. Escolha outra categoria.",
  invalid_payment_account: "Escolha uma conta bancária para o pagamento.",
  invalid_movement_account: "Use uma conta bancária para receitas e transferências.",
  movement_before_opening: "A data do lançamento deve ser igual ou posterior ao saldo inicial das contas selecionadas.",
  opening_after_movement: "A data do saldo inicial deve ser igual ou anterior ao primeiro lançamento.",
  amount_out_of_range: "O valor ultrapassa o limite aceito.",
  create_conflict: "Este cadastro já foi salvo com outros dados. Atualize a página para conferir.",
  movement_has_receivables: "A data ou o valor conflita com valores a receber vinculados. Revise os vínculos antes de salvar.",
};

const invalidInput = { ok: false, message: "Confira os dados e os valores informados." } as const;

function field(form: FormData, name: string) {
  const value = form.get(name);
  return typeof value === "string" ? value.trim() : "";
}

function signedCents(value: string) {
  if (!value.startsWith("-")) return parseAmount(value);
  const amount = parseAmount(value.slice(1));
  return amount === undefined ? undefined : -amount;
}

async function save(path: Path, viewKey: string | null, payload: object): Promise<Result> {
  const response = await financialRequest(path, viewKey, payload);
  if (response?.ok) {
    const { id }: { id: string } = await response.json();
    revalidatePath("/", "layout");
    return { ok: true, id };
  }
  if (response?.status === 412) return { ok: false, message: "Sua sessão mudou. Recarregue a página e tente novamente." };
  if (response && response.status < 500) {
    const { detail }: { detail?: unknown } = await response.json().catch(() => ({}));
    if (typeof detail === "string" && Object.hasOwn(validationMessages, detail)) {
      return { ok: false, message: validationMessages[detail] };
    }
    if (response.status === 422) return invalidInput;
    return { ok: false, message: "Este item está indisponível ou mudou. Atualize a página e tente novamente." };
  }
  return { ok: false, message: path === "manual-account-remove"
    ? "Não foi possível remover. Tente novamente em instantes."
    : "Não foi possível salvar. Tente novamente em instantes." };
}

export async function saveManualAccount(viewKey: string | null, form: FormData): Promise<Result> {
  if (!(form instanceof FormData)) return invalidInput;
  const openingCents = signedCents(field(form, "opening") || "0");
  const limit = field(form, "limit");
  const limitCents = limit ? parseAmount(limit) : null;
  if (openingCents === undefined || limitCents === undefined) return invalidInput;
  return save("manual-account", viewKey, {
    id: field(form, "id"), create: field(form, "create") === "true", kind: field(form, "kind"),
    name: field(form, "name"), institution: field(form, "institution"), openingCents,
    openingOn: field(form, "openingOn"), limitCents, lastFour: field(form, "lastFour") || null,
    closingDay: field(form, "closingDay") ? Number(field(form, "closingDay")) : null,
    dueDay: field(form, "dueDay") ? Number(field(form, "dueDay")) : null,
    paymentAccountId: field(form, "paymentAccountId") || null,
  });
}

export async function setManualAccountArchived(viewKey: string | null, form: FormData): Promise<Result> {
  if (!(form instanceof FormData)) return invalidInput;
  return save("manual-account-archive", viewKey, { id: field(form, "id"), archived: field(form, "archived") === "true" });
}

export async function removeManualAccount(viewKey: string | null, form: FormData): Promise<Result> {
  if (!(form instanceof FormData)) return invalidInput;
  return save("manual-account-remove", viewKey, { id: field(form, "id") });
}

export async function saveManualMovement(viewKey: string | null, form: FormData): Promise<Result> {
  if (!(form instanceof FormData)) return invalidInput;
  const amountCents = parseAmount(field(form, "amount"));
  if (!amountCents) return invalidInput;
  return save("manual-movement", viewKey, {
    id: field(form, "id"), create: field(form, "create") === "true", kind: field(form, "kind"),
    accountId: field(form, "accountId"), destinationId: field(form, "destinationId") || null,
    categoryId: field(form, "categoryId") || null, occurredOn: field(form, "occurredOn"),
    description: field(form, "description"), amountCents,
  });
}
