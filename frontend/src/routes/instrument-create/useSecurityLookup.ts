import { useEffect, useRef, useState } from "react";
import { previewInstrumentCard } from "../../api/instruments";
import { errorMessage } from "../../lib/format";
import type { InstrumentCardCreatePayload, InstrumentCardDraft } from "../../types/instrument";

export const normalizedSecurityIsin = (value: string) => value.replace(/[\s-]+/g, "").toUpperCase();

/** Manual edits (including cleared fields) survive a repeated lookup. */
export function mergeSecurityDraft<T extends { isin: string }>(
  current: T, draft: InstrumentCardDraft, edited: ReadonlySet<keyof T>
): T {
  const next = { ...current, isin: draft.isin ?? current.isin };
  for (const key of Object.keys(current) as (keyof T)[]) {
    const value = draft[key as keyof InstrumentCardDraft];
    if (key !== "isin" && !edited.has(key)) {
      next[key] = (value == null ? "" : String(value)) as T[keyof T];
    }
  }
  return next;
}

export function securityDraftPayload(draft: InstrumentCardDraft | null, isin: string): Partial<InstrumentCardCreatePayload> {
  if (!draft || draft.isin !== normalizedSecurityIsin(isin)) return {};
  const { missing_fields: _missing, warnings: _warnings, issuer_url: _url, field_sources: _sources, ...fields } = draft;
  return fields;
}

export default function useSecurityLookup<T extends { isin: string }>(
  kind: "bond" | "certificate", initial: T, empty: T, active: boolean
) {
  const [form, setForm] = useState(initial);
  const [draft, setDraft] = useState<InstrumentCardDraft | null>(null);
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const edited = useRef(new Set<keyof T>(
    (Object.keys(initial) as (keyof T)[]).filter(key => key !== "isin" && Boolean(initial[key]))
  ));
  const generation = useRef(0);
  const formRef = useRef(form);
  formRef.current = form;

  useEffect(() => {
    generation.current += 1;
    setLoading(false);
    return () => { generation.current += 1; };
  }, [active]);

  function patch(patch: Partial<T>) {
    const current = formRef.current;
    const different = patch.isin !== undefined && normalizedSecurityIsin(patch.isin) !== normalizedSecurityIsin(current.isin);
    if (different) {
      generation.current += 1;
      setLoading(false);
      setDraft(null);
      setWarnings([]);
      setError("");
      if (current.isin) edited.current.clear();
    }
    for (const key of Object.keys(patch) as (keyof T)[]) {
      if (key !== "isin") edited.current.add(key);
    }
    const next = { ...(different && current.isin ? empty : current), ...patch };
    formRef.current = next;
    setForm(next);
  }

  async function search() {
    const isin = normalizedSecurityIsin(formRef.current.isin);
    if (!isin) return;
    const request = ++generation.current;
    setLoading(true);
    setError("");
    setWarnings([]);
    try {
      const result = await previewInstrumentCard({ identifier: isin, instrument_type: kind });
      if (request !== generation.current) return;
      setDraft(result.draft);
      setWarnings(result.warnings);
      setForm(current => mergeSecurityDraft(current, result.draft, edited.current));
    } catch (err) {
      if (request === generation.current) setError(errorMessage(err));
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }

  /** Il campo l'hai scritto tu: la fonte non lo sovrascrive più. */
  const isEdited = (key: string) => edited.current.has(key as keyof T);

  return { form, draft, warnings, error, loading, patch, search, isEdited };
}
