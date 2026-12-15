import type { UserSummary, Vote } from './lounge';

export type VoteKind = 'post' | 'reply';
export interface VoteState {
  score: number;
  my_vote: Vote;
}
export interface FollowState {
  following: boolean;
  follower_count: number;
  blocked: boolean;
}

export interface SyncSend {
  vote: (kind: VoteKind, id: string, value: Vote) => Promise<VoteState>;
  follow: (
    username: string,
    follow: boolean,
  ) => Promise<{ following: boolean; follower_count: number }>;
  summary: (username: string) => Promise<UserSummary>;
}

export function followState(person: {
  is_following: boolean;
  follower_count: number;
  is_blocked: boolean;
}): FollowState {
  return {
    following: person.is_following,
    follower_count: person.follower_count,
    blocked: person.is_blocked,
  };
}

interface Entry<S, I> {
  /** The newest state the server has confirmed or a list has shown. */
  confirmed: S;
  /** Clock time of `confirmed`; an answer to a request started before it is older. */
  at: number;
  /** The viewer's latest choice while it is not yet confirmed. */
  wanted: I | null;
  sending: boolean;
  error: string | null;
  /** Which button the failed choice came from, so only that one shows the error. */
  errorFrom: string | null;
  /** Clock time of a block saved meanwhile; it outranks an answer to a request sent before it. */
  blockedAt: number;
}

interface Channel<S, I> {
  intent: (state: S) => I;
  /** The state as it will be once the choice is saved, shown straight away. */
  apply: (state: S, intent: I) => S;
}

const VOTES: Channel<VoteState, Vote> = {
  intent: (state) => state.my_vote,
  apply: (state, vote) => ({ score: state.score - state.my_vote + vote, my_vote: vote }),
};

const FOLLOWS: Channel<FollowState, boolean> = {
  intent: (state) => state.following,
  apply: (state, following) => ({
    following,
    follower_count: Math.max(0, state.follower_count + Number(following) - Number(state.following)),
    blocked: false,
  }),
};

function blank<S, I>(confirmed: S, at: number): Entry<S, I> {
  return {
    confirmed,
    at,
    wanted: null,
    sending: false,
    error: null,
    errorFrom: null,
    blockedAt: 0,
  };
}

function same<S extends object>(a: S, b: S) {
  return (Object.keys(a) as (keyof S)[]).every((key) => a[key] === b[key]);
}

/**
 * The viewer's votes and follows, shared by every screen that shows them.
 * Lists stamp a request when it starts and hand over what it returns, so an
 * answer that was already on its way before a newer one can never undo it.
 */
export function createSync(send: SyncSend) {
  let clock = 0;
  let version = 0;
  let generation = 0;
  /** Clock time of the last account change; anything stamped before it belongs to that account. */
  let since = 0;
  let votes = new Map<string, Entry<VoteState, Vote>>();
  let people = new Map<string, Entry<FollowState, boolean>>();
  let summaries = new Map<string, Promise<UserSummary>>();
  let viewer: string | null = null;
  const listeners = new Set<() => void>();

  function changed() {
    version += 1;
    listeners.forEach((listener) => listener());
  }

  function shown<S, I>(channel: Channel<S, I>, entry: Entry<S, I>): S {
    return entry.wanted === null ? entry.confirmed : channel.apply(entry.confirmed, entry.wanted);
  }

  function entryFor<S, I>(map: Map<string, Entry<S, I>>, key: string, fallback: S) {
    let entry = map.get(key);
    if (!entry) {
      entry = blank(fallback, 0);
      map.set(key, entry);
    }
    return entry;
  }

  function seen<S extends object, I>(
    channel: Channel<S, I>,
    map: Map<string, Entry<S, I>>,
    key: string,
    state: S,
    stamp: number,
  ) {
    if (stamp <= since) return false;
    const entry = map.get(key);
    if (!entry) {
      map.set(key, blank(state, stamp));
      return true;
    }
    if (stamp <= entry.at) return false;
    const before = shown(channel, entry);
    entry.confirmed = state;
    entry.at = stamp;
    const cleared = entry.error !== null;
    entry.error = null;
    return cleared || !same(before, shown(channel, entry));
  }

  // One request per item at a time. Taps made meanwhile only change `wanted`,
  // and the next request sends whatever the viewer chose last.
  async function flush<S, I>(
    channel: Channel<S, I>,
    entry: Entry<S, I>,
    request: (intent: I) => Promise<S>,
  ) {
    if (entry.sending || entry.wanted === null) return;
    const wanted = entry.wanted;
    if (channel.intent(entry.confirmed) === wanted) {
      entry.wanted = null;
      changed();
      return;
    }
    const started = generation;
    const sentAt = ++clock;
    entry.sending = true;
    try {
      const result = await request(wanted);
      if (started !== generation) return;
      if (entry.blockedAt < sentAt) {
        entry.confirmed = result;
        entry.at = ++clock;
      }
      if (entry.wanted === wanted) entry.wanted = null;
    } catch (err) {
      if (started !== generation) return;
      entry.wanted = null;
      if (entry.blockedAt < sentAt)
        entry.error = err instanceof Error ? err.message : 'Please try again.';
    } finally {
      if (started === generation) {
        entry.sending = false;
        changed();
        void flush(channel, entry, request);
      }
    }
  }

  function choose<S, I>(
    channel: Channel<S, I>,
    entry: Entry<S, I>,
    intent: I,
    from: string | null,
    request: (intent: I) => Promise<S>,
  ) {
    entry.wanted = intent;
    entry.error = null;
    entry.errorFrom = from;
    changed();
    void flush(channel, entry, request);
  }

  function reset() {
    generation += 1;
    since = clock;
    votes = new Map();
    people = new Map();
    summaries = new Map();
    changed();
  }

  const voteKey = (kind: VoteKind, id: string) => `${kind}:${id}`;

  return {
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    /** Changes whenever anything shown might have; a snapshot for React. */
    version: () => version,
    /** Take one when a request starts and pass it back with what the request returned. */
    stamp: () => ++clock,
    /** Sign-in and sign-out call this, so nothing one account saw carries over to the next. */
    viewerChanged(id: string | null) {
      if (id === viewer) return;
      viewer = id;
      reset();
    },

    vote(kind: VoteKind, row: { id: string } & VoteState): VoteState & { error: string | null } {
      const entry = votes.get(voteKey(kind, row.id));
      return entry
        ? { ...shown(VOTES, entry), error: entry.error }
        : { score: row.score, my_vote: row.my_vote, error: null };
    },
    castVote(kind: VoteKind, row: { id: string } & VoteState, value: Vote) {
      const entry = entryFor(votes, voteKey(kind, row.id), {
        score: row.score,
        my_vote: row.my_vote,
      });
      choose(VOTES, entry, value, null, (intent) => send.vote(kind, row.id, intent));
    },
    seenVotes(kind: VoteKind, rows: ({ id: string } & VoteState)[], stamp: number) {
      let moved = false;
      for (const row of rows)
        moved =
          seen(
            VOTES,
            votes,
            voteKey(kind, row.id),
            { score: row.score, my_vote: row.my_vote },
            stamp,
          ) || moved;
      if (moved) changed();
    },

    /** `from` names the button asking, so a failed follow shows its error only there. */
    person(
      username: string,
      fallback: FollowState,
      from: string,
    ): FollowState & { error: string | null } {
      const entry = people.get(username);
      if (!entry) return { ...fallback, error: null };
      return { ...shown(FOLLOWS, entry), error: entry.errorFrom === from ? entry.error : null };
    },
    follow(username: string, fallback: FollowState, follow: boolean, from: string) {
      const entry = entryFor(people, username, fallback);
      choose(FOLLOWS, entry, follow, from, async (intent) => ({
        ...(await send.follow(username, intent)),
        blocked: false,
      }));
    },
    seenPerson(username: string, state: FollowState, stamp: number) {
      if (seen(FOLLOWS, people, username, state, stamp)) changed();
    },
    /** A collector at a glance. Previews repeat often, so each is fetched once per sign-in. */
    summary(username: string, fresh = false): Promise<UserSummary> {
      const cached = summaries.get(username);
      if (cached && !fresh) return cached;
      const started = generation;
      const stamp = ++clock;
      const kept = summaries;
      const request: Promise<UserSummary> = send.summary(username).then(
        (summary) => {
          if (
            started === generation &&
            seen(FOLLOWS, people, username, followState(summary), stamp)
          )
            changed();
          return summary;
        },
        (err: unknown) => {
          if (kept.get(username) === request) kept.delete(username);
          throw err;
        },
      );
      summaries.set(username, request);
      return request;
    },
    /** Record a block or unblock that has already been saved. */
    blocked(username: string, blocked: boolean, fallback?: FollowState) {
      summaries.delete(username);
      const known = people.get(username);
      if (!known && !fallback) return;
      const entry = known ?? entryFor(people, username, fallback!);
      const current = shown(FOLLOWS, entry);
      entry.wanted = null;
      entry.error = null;
      entry.at = ++clock;
      entry.blockedAt = entry.at;
      entry.confirmed = {
        following: blocked ? false : current.following,
        follower_count:
          blocked && current.following
            ? Math.max(0, current.follower_count - 1)
            : current.follower_count,
        blocked,
      };
      changed();
    },
  };
}

export type Sync = ReturnType<typeof createSync>;
