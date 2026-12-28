import type { ReactNode } from "react";

/** Un interruttore acceso/spento con la sua etichetta (es. "Banda" in Posizioni). */
export default function Switch({ checked, onChange, children, disabled }: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  children: ReactNode;
  disabled?: boolean;
}) {
  return <button type="button" role="switch" className="switch" aria-checked={checked} disabled={disabled}
    onClick={() => onChange(!checked)}>
    <i aria-hidden="true" />{children}
  </button>;
}
