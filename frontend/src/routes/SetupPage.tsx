import { FormEvent, useState } from "react";

import { useAuth } from "../auth/AuthContext";
import { AuthCard, NewPasswordField } from "../components/AuthCard";
import Icon from "../components/ui/Icon";
import { errorMessage } from "../lib/format";

export default function SetupPage() {
  const { setup } = useAuth();
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password) {
      setError("Inserisci username e password.");
      return;
    }
    if (password !== confirmPassword) {
      setError("Le due password non coincidono.");
      return;
    }
    setLoading(true);
    setError("");
    try {
      await setup({
        username: username.trim(),
        password,
        display_name: displayName.trim() || null
      });
    } catch (currentError) {
      setError(errorMessage(currentError));
    } finally {
      setLoading(false);
    }
  }

  return <AuthCard title="Configurazione iniziale"
    lead="Crea l'utente principale: gestirà gli altri utenti, i backup e le cancellazioni.">
    <form className="auth-form" onSubmit={submit} noValidate>
      {error ? <div className="auth-error" role="alert"><Icon name="x" />{error}</div> : null}
      <label className="field-stack">
        <span>Username</span>
        <input type="text" value={username} autoComplete="username" autoFocus
          onChange={(event) => setUsername(event.target.value)} />
      </label>
      <label className="field-stack">
        <span>Nome visualizzato</span>
        <input type="text" value={displayName} placeholder="Facoltativo" onChange={(event) => setDisplayName(event.target.value)} />
        <small className="field-hint">Compare nel menu del profilo</small>
      </label>
      <NewPasswordField label="Password" value={password} onChange={setPassword} />
      <label className="field-stack">
        <span>Conferma password</span>
        <input type="password" value={confirmPassword} autoComplete="new-password"
          aria-invalid={confirmPassword && confirmPassword !== password ? true : undefined}
          onChange={(event) => setConfirmPassword(event.target.value)} />
      </label>
      <button className="button button-primary auth-submit" type="submit" disabled={loading}>
        {loading ? "Creazione in corso…" : "Crea utente principale"}
      </button>
    </form>
  </AuthCard>;
}
