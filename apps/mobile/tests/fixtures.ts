import type {
  Creator,
  LoungePost,
  LoungeReply,
  ProfilePage,
  UserSummary,
} from '@miscellary/shared';

export const ada: Creator = {
  username: 'ada',
  display_name: 'Ada',
  avatar_url: null,
  is_demo: false,
  deleted: false,
  supporter_tier: null,
};

export const bea: Creator = { ...ada, username: 'bea', display_name: 'Bea' };

export function post(change: Partial<LoungePost> = {}): LoungePost {
  return {
    id: 'p1',
    title: 'Show me your foils',
    body: 'Post your best foil pulls.',
    author: ada,
    author_badge: null,
    created_at: '2026-12-01T10:00:00Z',
    edited: false,
    draft: false,
    removed: false,
    topic: 'show',
    style: 'plain',
    can_edit: false,
    can_delete: false,
    score: 5,
    my_vote: 0,
    saved: false,
    saved_folder: null,
    unread: false,
    reply_count: 2,
    cards: [],
    ...change,
  };
}

export function reply(change: Partial<LoungeReply> = {}): LoungeReply {
  return {
    id: 'r1',
    body: 'Here is mine.',
    author: bea,
    author_badge: null,
    is_op: false,
    parent_id: null,
    created_at: '2026-12-01T11:00:00Z',
    edited: false,
    removed: false,
    can_edit: false,
    can_delete: false,
    score: 2,
    my_vote: 0,
    child_count: 0,
    cards: [],
    ...change,
  };
}

export function summary(person: Creator, change: Partial<UserSummary> = {}): UserSummary {
  return {
    ...person,
    ring_style: null,
    supporter_months: 0,
    bio: '',
    created_at: '2025-01-01T00:00:00Z',
    card_count: 10,
    set_count: 1,
    follower_count: 4,
    featured_card: null,
    is_me: false,
    is_following: false,
    is_blocked: false,
    ...change,
  };
}

export function page<T>(results: T[], next: string | null = null) {
  return { count: results.length, next, previous: null, results };
}

export function profile(person: Creator, change: Partial<ProfilePage> = {}): ProfilePage {
  return {
    username: person.username,
    display_name: person.display_name,
    bio: '',
    showcase_title: '',
    binder_colour: '',
    avatar_url: null,
    is_demo: false,
    created_at: '2025-01-01T00:00:00Z',
    follower_count: 4,
    following_count: 0,
    set_count: 0,
    card_count: 0,
    is_following: false,
    is_me: false,
    is_blocked: false,
    showcase: [],
    sets: [],
    ...change,
  };
}
