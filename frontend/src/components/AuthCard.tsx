import { useId, type ReactNode } from "react";

import { version } from "../../package.json";
import { BrandMark } from "./ui/Icon";

/** La card centrata dell'accesso e della prima configurazione, con il marchio
 *  sopra il titolo e la versione in fondo. */
export function AuthCard({ title, lead, children }: { title: string; lead: ReactNode; children: ReactNode }) {
  return <main className="auth-page">
    <div className="auth-stack">
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="brand auth-brand">
          <BrandMark />
          <span className="brand-name">Investimenti<small>Analysis studio</small></span>
        </div>
        <h1 id="auth-title">{title}</h1>
        <p className="auth-lead">{lead}</p>
        {children}
      </section>
      <p className="auth-foot">Versione {version} · i dati restano sul tuo server</p>
    </div>
  </main>;
}

/** Quanto è robusta una password, da 0 a 4: lunghezza e varietà dei caratteri.
 *  È un'indicazione mentre si scrive, il backend chiede solo 8 caratteri. */
export function passwordStrength(password: string): number {
  if (!password) return 0;
  if (password.length < 8) return 1;
  const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((rule) => rule.test(password)).length;
  let score = 2;
  if (password.length >= 12 || kinds >= 3) score += 1;
  if (password.length >= 14 && kinds >= 3) score += 1;
  return score;
}

const STRENGTH_LABELS = ["", "troppo corta", "sufficiente", "buona", "robusta"];

/** Un campo per la nuova password con la robustezza sotto, fuori dall'etichetta:
 *  il nome del campo resta il suo, il giudizio lo descrive. */
export function NewPasswordField({ label, value, onChange, className = "field-stack" }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  className?: string;
}) {
  const id = useId();
  return <div className="new-password">
    <label className={className}>
      <span>{label}</span>
      <input type="password" value={value} autoComplete="new-password" aria-describedby={id}
        onChange={(event) => onChange(event.target.value)} />
    </label>
    <StrengthMeter password={value} id={id} />
  </div>;
}

function StrengthMeter({ password, id }: { password: string; id?: string }) {
  const score = passwordStrength(password);
  return <div className="strength" id={id}>
    <div className="strength-bar" aria-hidden="true">
      {[1, 2, 3, 4].map((step) => <span key={step} className={step <= score ? (score === 1 ? "on weak" : "on") : undefined} />)}
    </div>
    <small>{score ? `Password ${STRENGTH_LABELS[score]}` : "Almeno 8 caratteri"}</small>
  </div>;
}
