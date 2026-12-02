"use client";

import { type FormEvent, type ReactNode, useState, useTransition } from "react";
import { useSessionViewKey } from "../../components/layout/session-view-provider";
import { useSnackbar } from "../../components/layout/snackbar-provider";
import { CatalogDialog } from "./catalog-dialog";
import styles from "./manual-ledger.module.css";

type Save = (viewKey: string | null, form: FormData) => Promise<{ ok: true; id: string } | { ok: false; message: string }>;

export function ManualDialog({ title, action, onClose, onSaved, children, successMessage, submitLabel = "Salvar", destructive = false }: {
  title: string;
  action: Save;
  onClose: () => void;
  onSaved?: () => void;
  children: ReactNode;
  successMessage: string;
  submitLabel?: string;
  destructive?: boolean;
}) {
  const viewKey = useSessionViewKey();
  const notify = useSnackbar();
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState("");

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setError("");
    startTransition(async () => {
      const result = await action(viewKey, form);
      if (!result.ok) {
        setError(result.message);
        return;
      }
      notify(successMessage);
      onClose();
      onSaved?.();
    });
  }

  return <CatalogDialog title={title} onClose={() => { if (!pending) onClose(); }} mobileFullscreen>
    <form onSubmit={submit} aria-busy={pending}>
      <fieldset className={styles.fieldset} disabled={pending}>
        {children}
        {error && <p className={styles.error} role="alert">{error}</p>}
        <div className="report-filters">
          <button className={`report-button ${destructive ? styles.danger : styles.primary}`} type="submit">
            {pending ? (destructive ? "Removendo…" : "Salvando…") : submitLabel}
          </button>
          <button className="report-button" type="button" onClick={onClose}>Cancelar</button>
        </div>
      </fieldset>
    </form>
  </CatalogDialog>;
}

export function decimalInput(cents: number | null | undefined) {
  return cents == null ? "" : (cents / 100).toFixed(2).replace(".", ",");
}
