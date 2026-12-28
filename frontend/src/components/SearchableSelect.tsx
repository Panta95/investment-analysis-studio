import { useEffect, useId, useMemo, useRef, useState } from "react";

export interface SearchableOption {
  value: string;
  label: string;
  /** Testo secondario mostrato in grigio (es. simbolo, tipo strumento). */
  detail?: string;
  searchText?: string;
}

/** Case- e accent-insensitive: "società" trova "societa", "Msci" trova "MSCI". */
export function normalizeForSearch(text: string): string {
  return text
    .toLowerCase()
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "");
}

export function filterOptions(
  options: SearchableOption[],
  query: string
): SearchableOption[] {
  const needle = normalizeForSearch(query.trim());
  if (!needle) return options;
  return options.filter((option) =>
    normalizeForSearch(`${option.label} ${option.detail ?? ""} ${option.searchText ?? ""}`).includes(needle)
  );
}

/**
 * Una tendina di selezione che si filtra digitando: come un <select>, ma con
 * una barra di ricerca. Nasce per scegliere un ETF fra molte schede senza
 * scorrere l'intero elenco. Meccaniche prese in prestito da GlobalSearch
 * (frecce/Invio/Esc, indice evidenziato) e da UtilityMenu (chiusura al
 * click-fuori); le voci riusano lo stile .dense-list-item.
 */
export default function SearchableSelect({
  value,
  onChange,
  options,
  label,
  placeholder,
  disabled = false,
  name,
  error
}: {
  value: string;
  onChange: (value: string) => void;
  options: SearchableOption[];
  /** Se presente, avvolge il campo in .field-stack con l'etichetta. */
  label?: string;
  placeholder?: string;
  disabled?: boolean;
  name?: string;
  error?: string;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(0);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);

  const selected = useMemo(
    () => options.find((option) => option.value === value) ?? null,
    [options, value]
  );

  const filtered = useMemo(
    () => (open ? filterOptions(options, query) : options),
    [open, options, query]
  );

  // L'evidenziazione non deve restare fuori dalla lista filtrata.
  useEffect(() => {
    setHighlight((current) => Math.min(current, Math.max(filtered.length - 1, 0)));
  }, [filtered.length]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) close();
    }
    window.addEventListener("pointerdown", onPointerDown);
    return () => window.removeEventListener("pointerdown", onPointerDown);
  }, [open]);

  function openMenu() {
    if (disabled) return;
    setQuery("");
    setHighlight(0);
    setOpen(true);
  }

  function close() {
    setOpen(false);
    setQuery("");
  }

  function pick(option: SearchableOption) {
    onChange(option.value);
    close();
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (!open && (event.key === "ArrowDown" || event.key === "Enter")) {
      event.preventDefault();
      openMenu();
      return;
    }
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setHighlight((current) => Math.min(current + 1, filtered.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setHighlight((current) => Math.max(current - 1, 0));
    } else if (event.key === "Enter" && open) {
      event.preventDefault();
      if (filtered[highlight]) pick(filtered[highlight]);
    } else if (event.key === "Tab") {
      close();
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  }

  // Chiuso mostra la scelta corrente; aperto mostra cosa si sta digitando.
  const inputValue = open ? query : selected?.label ?? "";

  return (
    <div
      className={`searchable-select${label ? " field-stack compact-field" : ""}`}
      ref={rootRef}
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) close(); }}
    >
      {label ? <label htmlFor={id}>{label}</label> : null}
      <div className="searchable-select-control">
        <input
          ref={inputRef}
          id={id}
          name={name}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-autocomplete="list"
          aria-controls={open ? `${id}-options` : undefined}
          aria-activedescendant={open && filtered[highlight] ? `${id}-option-${highlight}` : undefined}
          autoComplete="off"
          disabled={disabled}
          placeholder={placeholder}
          value={inputValue}
          onFocus={openMenu}
          onClick={openMenu}
          onChange={(event) => {
            setQuery(event.target.value);
            setHighlight(0);
            if (!open) setOpen(true);
          }}
          onKeyDown={onKeyDown}
        />
        {open ? (
          <div id={`${id}-options`} className="searchable-select-menu dense-list" role="listbox" aria-label={label}>
            {filtered.length ? (
              filtered.map((option, index) => (
                <button
                  type="button"
                  id={`${id}-option-${index}`}
                  tabIndex={-1}
                  key={option.value}
                  role="option"
                  aria-selected={option.value === value}
                  className={
                    index === highlight ? "dense-list-item active" : "dense-list-item"
                  }
                  // onMouseMove e non onMouseEnter: chi naviga con le frecce non
                  // deve vedersi rubare l'evidenziazione dal semplice passaggio.
                  onMouseMove={() => setHighlight(index)}
                  onClick={() => pick(option)}
                >
                  <strong>{option.label}</strong>
                  {option.detail ? <small>{option.detail}</small> : null}
                </button>
              ))
            ) : (
              <p className="searchable-select-empty">Nessun risultato.</p>
            )}
          </div>
        ) : null}
      </div>
      {error ? <small id={`${id}-error`} className="field-error">{error}</small> : null}
    </div>
  );
}
