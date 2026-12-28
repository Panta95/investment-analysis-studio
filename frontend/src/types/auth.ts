export type UserRole = "admin" | "member";

export interface AuthUser {
  id: string;
  username: string;
  display_name: string | null;
  role: UserRole;
  can_delete: boolean;
  /** La sezione Cripto: chi non ce l'ha non la vede. */
  crypto_enabled?: boolean;
  /** Può creare token per l'assistente (l'amministratore sempre). */
  api_tokens_enabled?: boolean;
  is_active: boolean;
  /** Valorizzato sui profili gestiti: l'id di chi li cura. */
  managed_by?: string | null;
  /** L'ultima versione dell'app di cui ha visto le novità; null se mai registrata. */
  last_seen_version?: string | null;
  created_at: string;
  updated_at: string;
}

export interface AuthSession {
  needs_setup: boolean;
  /** Chi ha fatto login: decide i permessi. */
  user: AuthUser | null;
  /** Il profilo gestito per cui sta lavorando: i dati sono i suoi. */
  acting_as?: AuthUser | null;
  managed_profiles?: AuthUser[];
  /** L'accesso per l'assistente, per chi può creare token. */
  assistant_access?: ApiAccessState | null;
}

/** Un utente nell'elenco dell'amministratore, con l'uso delle sessioni. */
export interface UserAdminRow extends AuthUser {
  last_used_at?: string | null;
  session_count?: number;
}

export interface UserListResponse {
  results: UserAdminRow[];
  total: number;
}

/** Una persona gestita in breve, per la sua card. */
export interface ManagedProfileOverview {
  profile: AuthUser;
  total_wealth: number;
  account_count: number;
  portfolio_count: number;
  state_count: number;
  last_state_as_of?: string | null;
}

export interface SessionInfo {
  /** Impronta troncata dell'hash del token: distingue le righe, non apre niente. */
  id: string;
  created_at: string;
  last_used_at: string;
  expires_at: string;
  current: boolean;
  /** Browser e sistema ("Firefox su Windows"); null per le sessioni aperte
   *  prima che si registrassero, o non riconosciute. */
  device?: string | null;
}

export interface SessionListResponse {
  results: SessionInfo[];
  total: number;
  /** Quanto dura una sessione dall'ultimo uso. */
  ttl_hours?: number | null;
}

/** Le aree dell'app che un token per l'assistente può aprire. */
export type ApiTokenArea = "patrimonio" | "import" | "strumenti" | "analisi" | "fisco" | "cripto" | "diagnostica";
export type ApiTokenAccess = "read" | "write";

/** Un token per l'assistente: aree, proprietario dei dati, permessi in più. */
export interface ApiTokenInfo {
  id: string;
  name: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
  state: "active" | "expired" | "revoked";
  areas: Partial<Record<ApiTokenArea, ApiTokenAccess>>;
  /** Il proprietario dei dati: l'autore o un suo profilo gestito. */
  subject_user_id: string;
  subject_display_name: string | null;
  subject_username: string | null;
  can_delete: boolean;
  admin_rights: boolean;
  mask_identifiers: boolean;
  /** L'apertura di questo token: ognuno si apre e si mette in pausa da solo. */
  access: ApiAccessState;
}

/** Una riga del registro: scrittura, rifiuto (anche di una lettura) o backup. */
export interface ApiTokenActivity {
  token_id: string;
  token_name: string;
  at: string;
  kind: "write" | "refused" | "backup";
  area: ApiTokenArea | null;
  method: string;
  /** null nella vista dell'amministratore: il percorso resta all'utente. */
  path: string | null;
  status: number;
  reason: string | null;
}

/** paused: in pausa; timed: aperto fino a open_until; open: senza scadenza.
 *  Vale per un token o, riassunto, per tutti i token attivi dell'utente. */
export interface ApiAccessState {
  state: "paused" | "timed" | "open";
  open_until: string | null;
}

export type ApiAccessChoice = "1h" | "2h" | "4h" | "always";

export interface ApiTokenListResponse {
  results: ApiTokenInfo[];
  total: number;
  activity: ApiTokenActivity[];
  durations: number[];
  access: ApiAccessState;
  areas: { id: ApiTokenArea; label: string; default: ApiTokenAccess }[];
  max_active: number;
  /** Cosa può chiedere il pannello «Nuovo token». */
  allows: { admin_rights: boolean; can_delete: boolean };
}

/** L'accesso per l'assistente di un altro utente, visto dall'amministratore. */
export interface AssistantAccessUser {
  user_id: string;
  username: string;
  display_name: string | null;
  is_active: boolean;
  enabled: boolean;
  access: ApiAccessState;
  tokens: ApiTokenInfo[];
  activity: ApiTokenActivity[];
}

export interface AssistantAccessUsersResponse {
  results: AssistantAccessUser[];
  total: number;
}

export interface ApiTokenCreatePayload {
  name: string;
  days: number;
  areas: Partial<Record<ApiTokenArea, ApiTokenAccess>>;
  subject_user_id: string | null;
  can_delete: boolean;
  admin_rights: boolean;
  /** Spento = «identificativi in chiaro». */
  mask_identifiers: boolean;
}
