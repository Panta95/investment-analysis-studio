import { setDiagnosticUser } from "../lib/telemetry";
import { AUTH_CHANGED_EVENT } from "../api/http";
import {
  ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState
} from "react";

import { UNAUTHORIZED_EVENT } from "../api/http";
import { actAs as actAsApi, getAuthSession, login as loginApi, logout as logoutApi, setupInitialAdmin } from "../api/auth";
import { clearFactorDrafts } from "../lib/factorDraft";
import { clearAnalysisDrafts } from "../lib/analysisDraft";
import type { ApiAccessState, AuthUser } from "../types/auth";

interface AuthContextValue {
  /** Chi ha fatto login: decide i permessi. */
  user: AuthUser | null;
  /** Il profilo gestito per cui si sta lavorando, se c'e'. */
  actingAs: AuthUser | null;
  /** Il proprietario dei dati delle pagine: il profilo attivo, altrimenti l'utente. */
  dataUserId: string | null;
  managedProfiles: AuthUser[];
  actAs: (profileId: string | null) => Promise<void>;
  needsSetup: boolean;
  initializing: boolean;
  isAdmin: boolean;
  canDelete: boolean;
  /** La sezione Cripto, del proprietario dei dati (anche un profilo gestito). */
  cryptoEnabled: boolean;
  login: (username: string, password: string) => Promise<void>;
  setup: (payload: {
    username: string;
    password: string;
    display_name?: string | null;
  }) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  /** L'accesso per l'assistente dell'amministratore; null per gli altri utenti. */
  assistantAccess: ApiAccessState | null;
  /** Aggiorna l'etichetta in testata appena la scheda del profilo cambia l'accesso. */
  setAssistantAccess: (access: ApiAccessState | null) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [actingAs, setActingAs] = useState<AuthUser | null>(null);
  const [managedProfiles, setManagedProfiles] = useState<AuthUser[]>([]);
  const [needsSetup, setNeedsSetup] = useState(false);
  const [initializing, setInitializing] = useState(true);
  const [assistantAccess, setAssistantAccess] = useState<ApiAccessState | null>(null);

  const sequence = useRef(0);
  const knownUser = useRef<string | null | undefined>(undefined);
  const channel = useRef<BroadcastChannel | null>(null);
  const acceptUser = useCallback((next: AuthUser | null, acting: AuthUser | null = null, profiles: AuthUser[] = []) => {
    // L'identita' che conta per bozze e richieste e' quella dei dati: cambiare
    // profilo equivale, per le pagine, a cambiare utente.
    const dataId = next ? (acting ?? next).id : null;
    if (!dataId || (knownUser.current !== undefined && knownUser.current !== dataId)) {
      clearAnalysisDrafts(); clearFactorDrafts();
    }
    knownUser.current = dataId;
    setDiagnosticUser(dataId);
    setUser(next);
    if (!next) setAssistantAccess(null);
    setActingAs(next ? acting : null);
    setManagedProfiles(next ? profiles : []);
  }, []);
  const announce = () => { try { channel.current?.postMessage("changed"); } catch { /* focus e risposte API restano autorevoli */ } };

  const refresh = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      const session = await getAuthSession();
      if (ticket !== sequence.current) return;
      setNeedsSetup(session.needs_setup);
      acceptUser(session.user, session.acting_as ?? null, session.managed_profiles ?? []);
      setAssistantAccess(session.assistant_access ?? null);
    } catch {
      if (ticket === sequence.current) { acceptUser(null); setAssistantAccess(null); }
    } finally {
      if (ticket === sequence.current) setInitializing(false);
    }
  }, [acceptUser]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const onUnauthorized = () => { sequence.current++; acceptUser(null); };
    const onChanged = () => { void refresh(); };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    window.addEventListener(AUTH_CHANGED_EVENT, onChanged);
    try { channel.current = new BroadcastChannel("investment-auth"); channel.current.onmessage = onChanged; } catch { /* header e 401 gestiscono anche il ripiego */ }
    return () => {
      window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
      window.removeEventListener(AUTH_CHANGED_EVENT, onChanged);
      channel.current?.close(); channel.current = null;
    };
  }, [refresh, acceptUser]);

  const login = useCallback(async (username: string, password: string) => {
    const ticket = ++sequence.current;
    const logged = await loginApi({ username, password });
    if (ticket !== sequence.current) return;
    acceptUser(logged);
    setNeedsSetup(false);
    announce();
  }, [acceptUser]);

  const setup = useCallback(
    async (payload: { username: string; password: string; display_name?: string | null }) => {
      const ticket = ++sequence.current;
      const created = await setupInitialAdmin(payload);
      if (ticket !== sequence.current) return;
      acceptUser(created);
      setNeedsSetup(false);
      announce();
    },
    [acceptUser]
  );

  const actAs = useCallback(async (profileId: string | null) => {
    const ticket = ++sequence.current;
    const session = await actAsApi(profileId);
    if (ticket !== sequence.current) return;
    acceptUser(session.user, session.acting_as ?? null, session.managed_profiles ?? []);
    announce();
  }, [acceptUser]);

  const logout = useCallback(async () => {
    const ticket = ++sequence.current;
    try {
      await logoutApi();
    } finally {
      if (ticket === sequence.current) { acceptUser(null); announce(); }
    }
  }, [acceptUser]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      actingAs,
      dataUserId: user ? (actingAs ?? user).id : null,
      managedProfiles,
      actAs,
      needsSetup,
      initializing,
      isAdmin: user?.role === "admin",
      canDelete: user?.role === "admin" || Boolean(user?.can_delete),
      cryptoEnabled: Boolean((actingAs ?? user)?.crypto_enabled),
      login,
      setup,
      logout,
      refresh,
      assistantAccess,
      setAssistantAccess
    }),
    [user, actingAs, managedProfiles, actAs, needsSetup, initializing, login, setup, logout, refresh, assistantAccess]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth deve essere usato dentro AuthProvider.");
  }
  return context;
}
