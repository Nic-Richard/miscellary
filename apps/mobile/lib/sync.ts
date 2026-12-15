import { useSyncExternalStore } from 'react';
import type { UserSummary, VoteState } from '@miscellary/shared';
import { createSync } from '@miscellary/shared';
import { apiFetch } from './api';

export { followState } from '@miscellary/shared';

export const sync = createSync({
  vote: (kind, id, value) =>
    apiFetch<VoteState>(`/api/v1/lounge/${kind === 'post' ? 'posts' : 'replies'}/${id}/vote/`, {
      method: value ? 'POST' : 'DELETE',
      ...(value ? { body: { value } } : {}),
    }),
  follow: (username, follow) =>
    apiFetch<{ following: boolean; follower_count: number }>(
      `/api/v1/users/${encodeURIComponent(username)}/follow/`,
      { method: follow ? 'POST' : 'DELETE' },
    ),
  summary: (username) =>
    apiFetch<UserSummary>(`/api/v1/users/${encodeURIComponent(username)}/summary/`),
});

/** The shared votes and follows, re-rendering whenever one changes anywhere. */
export function useSync() {
  useSyncExternalStore(sync.subscribe, sync.version, sync.version);
  return sync;
}
