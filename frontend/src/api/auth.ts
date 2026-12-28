import type {
  ApiAccessChoice,
  ApiAccessState,
  ApiTokenCreatePayload,
  ApiTokenInfo,
  ApiTokenListResponse,
  AssistantAccessUsersResponse,
  AuthSession,
  AuthUser,
  ManagedProfileOverview,
  SessionListResponse,
  UserListResponse
} from "../types/auth";
import { request } from "./http";

export async function getAuthSession(): Promise<AuthSession> {
  return request("/api/auth/session");
}

export async function setupInitialAdmin(payload: {
  username: string;
  password: string;
  display_name?: string | null;
}): Promise<AuthUser> {
  return request("/api/auth/setup", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function login(payload: {
  username: string;
  password: string;
}): Promise<AuthUser> {
  return request("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function logout(): Promise<void> {
  return request<void>("/api/auth/logout", { method: "POST" });
}

export async function listSessions(): Promise<SessionListResponse> {
  return request("/api/auth/sessions");
}

export async function logoutOtherSessions(): Promise<void> {
  return request<void>("/api/auth/sessions/logout-others", { method: "POST" });
}

export async function closeSession(sessionId: string): Promise<void> {
  return request<void>(`/api/auth/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" });
}

export async function updateMe(payload: { display_name: string | null }): Promise<AuthUser> {
  return request("/api/auth/me", { method: "PATCH", body: JSON.stringify(payload) });
}

/** Le novità della versione in uso sono state viste: il server registra la sua versione. */
export async function markVersionSeen(): Promise<AuthUser> {
  return request("/api/auth/me/seen-version", { method: "POST" });
}

export async function revokeUserSessions(userId: string): Promise<void> {
  return request<void>(`/api/users/${encodeURIComponent(userId)}/sessions`, {
    method: "DELETE"
  });
}

export async function changePassword(payload: {
  current_password: string;
  new_password: string;
}): Promise<void> {
  return request<void>("/api/auth/password", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function listUsers(): Promise<UserListResponse> {
  return request("/api/users");
}

export async function createUser(payload: {
  username: string;
  password: string;
  display_name?: string | null;
  can_delete?: boolean;
  crypto_enabled?: boolean;
}): Promise<AuthUser> {
  return request("/api/users", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function updateUser(
  userId: string,
  payload: {
    display_name?: string | null;
    can_delete?: boolean;
    crypto_enabled?: boolean;
    api_tokens_enabled?: boolean;
    is_active?: boolean;
    password?: string;
  }
): Promise<AuthUser> {
  return request(`/api/users/${encodeURIComponent(userId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

export async function deleteUser(userId: string): Promise<void> {
  return request<void>(`/api/users/${encodeURIComponent(userId)}`, {
    method: "DELETE"
  });
}

export async function actAs(userId: string | null): Promise<AuthSession> {
  return request("/api/auth/acting", {
    method: "POST",
    body: JSON.stringify({ user_id: userId })
  });
}

export async function managedProfilesOverview(): Promise<{ results: ManagedProfileOverview[]; total: number }> {
  return request("/api/profiles/overview");
}

export async function createManagedProfile(displayName: string): Promise<AuthUser> {
  return request("/api/profiles", {
    method: "POST",
    body: JSON.stringify({ display_name: displayName })
  });
}

export async function renameManagedProfile(profileId: string, displayName: string): Promise<AuthUser> {
  return request(`/api/profiles/${encodeURIComponent(profileId)}`, {
    method: "PATCH",
    body: JSON.stringify({ display_name: displayName })
  });
}

export async function deleteManagedProfile(profileId: string): Promise<void> {
  return request<void>(`/api/profiles/${encodeURIComponent(profileId)}`, {
    method: "DELETE"
  });
}

export async function listApiTokens(): Promise<ApiTokenListResponse> {
  return request("/api/auth/tokens");
}

export async function createApiToken(payload: ApiTokenCreatePayload): Promise<{ token: string; item: ApiTokenInfo }> {
  return request("/api/auth/tokens", { method: "POST", body: JSON.stringify(payload) });
}

/** Apre un token per una durata o senza scadenza, o lo mette in pausa (null). */
export async function setApiTokenAccess(tokenId: string, openFor: ApiAccessChoice | null): Promise<ApiAccessState> {
  return request(`/api/auth/tokens/${encodeURIComponent(tokenId)}/access`, {
    method: "PUT", body: JSON.stringify({ open_for: openFor }),
  });
}

/** Mette in pausa tutti i token; torna lo stato riassunto. */
export async function pauseAllApiTokens(): Promise<ApiAccessState> {
  return request("/api/auth/tokens/pause", { method: "POST" });
}

export async function revokeApiToken(tokenId: string): Promise<void> {
  return request<void>(`/api/auth/tokens/${encodeURIComponent(tokenId)}`, { method: "DELETE" });
}

/** L'accesso per l'assistente degli altri utenti (amministratore). */
export async function listAssistantAccessUsers(): Promise<AssistantAccessUsersResponse> {
  return request("/api/assistant-access/users");
}

export async function pauseUserAssistantAccess(userId: string): Promise<ApiAccessState> {
  return request(`/api/assistant-access/users/${encodeURIComponent(userId)}/pause`, { method: "POST" });
}

export async function revokeUserApiToken(userId: string, tokenId: string): Promise<void> {
  return request<void>(
    `/api/assistant-access/users/${encodeURIComponent(userId)}/tokens/${encodeURIComponent(tokenId)}`,
    { method: "DELETE" },
  );
}
