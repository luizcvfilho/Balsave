"use client";

import Button from "@mui/material/Button";
import Snackbar from "@mui/material/Snackbar";
import { createContext, type ReactNode, useCallback, useContext, useRef, useState } from "react";

const SnackbarContext = createContext<((message: string) => void) | null>(null);

export function SnackbarProvider({ children }: { children: ReactNode }) {
  const sequence = useRef(0);
  const [notice, setNotice] = useState<{ id: number; message: string }>();
  const notify = useCallback((message: string) => setNotice({ id: ++sequence.current, message }), []);
  const dismiss = () => setNotice(current => current?.id === notice?.id ? undefined : current);

  return <SnackbarContext.Provider value={notify}>
    {children}
    <div className="sr-only" role="status" aria-atomic="true"><span key={notice?.id}>{notice?.message}</span></div>
    {notice && <Snackbar key={notice.id} open message={<span aria-hidden="true">{notice.message}</span>}
      autoHideDuration={5000} transitionDuration={0}
      anchorOrigin={{ vertical: "bottom", horizontal: "right" }}
      onClose={(_, reason) => { if (reason !== "clickaway") dismiss(); }}
      action={<Button onClick={dismiss} color="inherit" aria-label="Fechar notificação" sx={{ minHeight: "44px" }}>Fechar</Button>}
      sx={{ "@media (max-width: 760px)": { bottom: "calc(76px + env(safe-area-inset-bottom))" } }}
      slotProps={{ content: { role: "group", sx: { bgcolor: "var(--green-soft)", color: "var(--ink)",
        border: "1px solid var(--green-border)", borderRadius: "var(--radius-card)", boxShadow: "var(--shadow)" } } }} />}
  </SnackbarContext.Provider>;
}

export function useSnackbar() {
  const notify = useContext(SnackbarContext);
  if (!notify) throw new Error("A snackbar provider is required.");
  return notify;
}
