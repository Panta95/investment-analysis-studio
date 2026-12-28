export interface ServerWatchlist {
  id: string;
  name: string;
  payload: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface WatchlistListResponse {
  results: ServerWatchlist[];
  total: number;
}
