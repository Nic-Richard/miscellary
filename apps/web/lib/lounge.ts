import type { LoungePost, LoungeReply, LoungeTopic, SavedFolder } from '@miscellary/shared';
import { apiFetch } from './api';

export const editPost = (
  id: string,
  changes: { title?: string; body?: string; topic?: LoungeTopic; publish?: boolean },
) => apiFetch<LoungePost>(`/api/v1/lounge/posts/${id}/`, { method: 'PATCH', body: changes });

export const editReply = (id: string, body: string) =>
  apiFetch<LoungeReply>(`/api/v1/lounge/replies/${id}/`, { method: 'PATCH', body: { body } });

export const savePost = (id: string, saved: boolean, folderId: number | null = null) =>
  apiFetch<{ saved: boolean; folder_id: number | null }>(`/api/v1/lounge/posts/${id}/save/`, {
    method: saved ? 'POST' : 'DELETE',
    ...(saved ? { body: { folder_id: folderId } } : {}),
  });

export const listFolders = () => apiFetch<SavedFolder[]>('/api/v1/me/lounge/folders/');

export const createFolder = (name: string) =>
  apiFetch<SavedFolder>('/api/v1/me/lounge/folders/', { method: 'POST', body: { name } });
