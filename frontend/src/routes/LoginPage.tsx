import { FormEvent, useState } from "react";

import { ApiError } from "../api/http";
import { useAuth } from "../auth/AuthContext";
import { AuthCard } from "../components/AuthCard";
import Icon from "../components/ui/Icon";
import { errorMessage } from "../lib/format";

type Problem = { text: string; field?: "username" | "password" | "both" };

/** Il messaggio del login: le credenziali sbagliate dicono anche il limite vero
 *  del backend (5 tentativi falliti in 15 minuti), il blocco dice di aspettare. */
function loginProblem(error: unknown): Problem {
  if (error instanceof ApiError && error.status === 401 && /credenziali/i.test(error.message)) {
    return {
      text: "Username o password non corretti. Dopo 5 tentativi falliti in 15 minuti l'accesso si blocca per qualche minuto.",
      field: "both"
    };
  }
  return { text: errorMessage(error) };
}

export default function LoginPage() {
  const { login } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [loading, setLoading] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!username.trim() || !password) {
      setProblem({ text: "Inserisci username e password.", field: !username.trim() ? "username" : "password" });
      return;
    }
    setLoading(true);
    setProblem(null);
    try {
      await login(username.trim(), password);
    } catch (currentError) {
      setProblem(loginProblem(currentError));
    } finally {
      setLoading(false);
    }
  }

  const wrong = (field: "username" | "password") =>
    problem?.field === field || problem?.field === "both" ? true : undefined;

  return <AuthCard title="Accedi" lead="I tuoi conti, portafogli e analisi.">
    <form className="auth-form" onSubmit={submit} noValidate>
      {problem ? <div className="auth-error" role="alert"><Icon name="x" />{problem.text}</div> : null}
      <label className="field-stack">
        <span>Username</span>
        <input type="text" value={username} autoComplete="username" autoFocus aria-invalid={wrong("username")}
          onChange={(event) => setUsername(event.target.value)} />
      </label>
      <label className="field-stack">
        <span>Password</span>
        <input type="password" value={password} autoComplete="current-password" aria-invalid={wrong("password")}
          onChange={(event) => setPassword(event.target.value)} />
      </label>
      <button className="button button-primary auth-submit" type="submit" disabled={loading}>
        {loading ? "Accesso in corso…" : "Accedi"}
      </button>
      <p className="auth-info"><Icon name="help" />Password dimenticata? La reimposta l&apos;utente principale da Utenti e profili.</p>
    </form>
  </AuthCard>;
}
