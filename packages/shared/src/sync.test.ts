import { describe, expect, it } from 'vitest';
import type { UserSummary, Vote } from './lounge';
import type { FollowState, VoteState } from './sync';
import { createSync } from './sync';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
}

function setup() {
  const votes: { id: string; value: Vote; answer: ReturnType<typeof deferred<VoteState>> }[] = [];
  const follows: {
    username: string;
    follow: boolean;
    answer: ReturnType<typeof deferred<{ following: boolean; follower_count: number }>>;
  }[] = [];
  const summaries: { username: string; answer: ReturnType<typeof deferred<UserSummary>> }[] = [];
  const sync = createSync({
    vote: (_kind, id, value) => {
      const answer = deferred<VoteState>();
      votes.push({ id, value, answer });
      return answer.promise;
    },
    follow: (username, follow) => {
      const answer = deferred<{ following: boolean; follower_count: number }>();
      follows.push({ username, follow, answer });
      return answer.promise;
    },
    summary: (username) => {
      const answer = deferred<UserSummary>();
      summaries.push({ username, answer });
      return answer.promise;
    },
  });
  return { sync, votes, follows, summaries };
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
const row = { id: 'r1', score: 2, my_vote: 0 as Vote };
const ada: FollowState = { following: false, follower_count: 4, blocked: false };
const adaSummary = {
  username: 'ada',
  is_following: false,
  follower_count: 4,
  is_blocked: false,
} as UserSummary;

describe('votes', () => {
  it('shows a vote straight away and keeps the server count', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    expect(sync.vote('reply', row)).toMatchObject({ score: 3, my_vote: 1 });
    votes[0]!.answer.resolve({ score: 9, my_vote: 1 });
    await settle();
    expect(sync.vote('reply', row)).toMatchObject({ score: 9, my_vote: 1 });
  });

  it('sends one request at a time and the last tap wins', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    sync.castVote('reply', row, -1);
    sync.castVote('reply', row, 1);
    sync.castVote('reply', row, -1);
    expect(votes).toHaveLength(1);
    expect(sync.vote('reply', row)).toMatchObject({ score: 1, my_vote: -1 });
    votes[0]!.answer.resolve({ score: 3, my_vote: 1 });
    await settle();
    expect(votes).toHaveLength(2);
    expect(votes[1]!.value).toBe(-1);
    expect(sync.vote('reply', row)).toMatchObject({ score: 1, my_vote: -1 });
    votes[1]!.answer.resolve({ score: 1, my_vote: -1 });
    await settle();
    expect(votes).toHaveLength(2);
    expect(sync.vote('reply', row)).toMatchObject({ score: 1, my_vote: -1 });
  });

  it('skips the second request when the viewer changes back in time', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    sync.castVote('reply', row, 0);
    sync.castVote('reply', row, 1);
    votes[0]!.answer.resolve({ score: 3, my_vote: 1 });
    await settle();
    expect(votes).toHaveLength(1);
  });

  it('keeps a saving vote over a list that loaded meanwhile, with other votes counted', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    // Others voted, but the list was read before this vote was saved.
    sync.seenVotes('reply', [{ ...row, score: 6 }], sync.stamp());
    expect(sync.vote('reply', row)).toMatchObject({ score: 7, my_vote: 1 });
    votes[0]!.answer.resolve({ score: 7, my_vote: 1 });
    await settle();
    expect(sync.vote('reply', row)).toMatchObject({ score: 7, my_vote: 1 });
  });

  it('ignores a list that started loading before the vote was saved', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    const stamp = sync.stamp();
    votes[0]!.answer.resolve({ score: 3, my_vote: 1 });
    await settle();
    sync.seenVotes('reply', [row], stamp);
    expect(sync.vote('reply', row)).toMatchObject({ score: 3, my_vote: 1 });
  });

  it('lets newer counts through once the vote is saved', async () => {
    const { sync, votes } = setup();
    sync.castVote('reply', row, 1);
    votes[0]!.answer.resolve({ score: 3, my_vote: 1 });
    await settle();
    sync.seenVotes('reply', [{ ...row, score: 8, my_vote: 1 }], sync.stamp());
    expect(sync.vote('reply', row)).toMatchObject({ score: 8, my_vote: 1 });
    // A vote changed on another device comes through too.
    sync.seenVotes('reply', [{ ...row, score: 6, my_vote: -1 }], sync.stamp());
    expect(sync.vote('reply', row)).toMatchObject({ score: 6, my_vote: -1 });
  });

  it('rolls back to the last saved state when a vote fails, and says why', async () => {
    const { sync, votes } = setup();
    sync.seenVotes('reply', [{ ...row, score: 5 }], sync.stamp());
    sync.castVote('reply', row, 1);
    votes[0]!.answer.reject(new Error('Offline'));
    await settle();
    expect(sync.vote('reply', row)).toEqual({ score: 5, my_vote: 0, error: 'Offline' });
    sync.castVote('reply', row, 1);
    expect(sync.vote('reply', row).error).toBeNull();
  });
});

describe('follows', () => {
  it('shares one answer and corrects old summaries', async () => {
    const { sync, follows } = setup();
    const stamp = sync.stamp();
    sync.follow('ada', ada, true, 'here');
    expect(sync.person('ada', ada, 'here')).toMatchObject({ following: true, follower_count: 5 });
    follows[0]!.answer.resolve({ following: true, follower_count: 7 });
    await settle();
    sync.seenPerson('ada', ada, stamp);
    expect(sync.person('ada', ada, 'here')).toMatchObject({ following: true, follower_count: 7 });
    sync.seenPerson('ada', { ...ada, following: true, follower_count: 9 }, sync.stamp());
    expect(sync.person('ada', ada, 'here')).toMatchObject({ following: true, follower_count: 9 });
  });

  it('reports a failed follow and puts it back', async () => {
    const { sync, follows } = setup();
    sync.follow('ada', ada, true, 'here');
    follows[0]!.answer.reject(new Error('Could not follow'));
    await settle();
    expect(sync.person('ada', ada, 'here')).toEqual({ ...ada, error: 'Could not follow' });
  });

  it('clears an old error once newer data arrives', async () => {
    const { sync, follows } = setup();
    sync.follow('ada', ada, true, 'here');
    follows[0]!.answer.reject(new Error('Could not follow'));
    await settle();
    sync.seenPerson('ada', ada, sync.stamp());
    expect(sync.person('ada', ada, 'here').error).toBeNull();
  });

  it('shows a failed follow only on the button that asked', async () => {
    const { sync, follows } = setup();
    sync.follow('ada', ada, true, 'rail');
    follows[0]!.answer.reject(new Error('Could not follow'));
    await settle();
    expect(sync.person('ada', ada, 'rail').error).toBe('Could not follow');
    expect(sync.person('ada', ada, 'header').error).toBeNull();
  });

  it('keeps a block over a follow answer that was already on its way', async () => {
    const { sync, follows } = setup();
    sync.follow('ada', ada, true, 'here');
    sync.blocked('ada', true, ada);
    follows[0]!.answer.resolve({ following: true, follower_count: 5 });
    await settle();
    expect(sync.person('ada', ada, 'here')).toMatchObject({ following: false, blocked: true });
  });

  it('drops the follow when blocking', () => {
    const { sync } = setup();
    sync.seenPerson('ada', { ...ada, following: true, follower_count: 5 }, sync.stamp());
    sync.blocked('ada', true, ada);
    expect(sync.person('ada', ada, 'here')).toMatchObject({
      following: false,
      follower_count: 4,
      blocked: true,
    });
  });
});

describe('summaries', () => {
  it('fetches each person once and feeds what it says into follows', async () => {
    const { sync, summaries } = setup();
    const first = sync.summary('ada');
    expect(sync.summary('ada')).toBe(first);
    expect(summaries).toHaveLength(1);
    summaries[0]!.answer.resolve({ ...adaSummary, is_following: true });
    await first;
    expect(sync.person('ada', ada, 'here').following).toBe(true);
  });

  it('fetches again after a block', () => {
    const { sync, summaries } = setup();
    void sync.summary('ada');
    sync.blocked('ada', true, ada);
    void sync.summary('ada');
    expect(summaries).toHaveLength(2);
  });
});

describe('switching accounts', () => {
  it('forgets everything and ignores answers meant for the last account', async () => {
    const { sync, votes, summaries } = setup();
    sync.viewerChanged('first');
    sync.seenPerson('ada', { ...ada, following: true }, sync.stamp());
    sync.castVote('reply', row, 1);
    const late = sync.summary('bea');
    sync.viewerChanged('second');
    expect(sync.person('ada', ada, 'here').following).toBe(false);
    votes[0]!.answer.resolve({ score: 3, my_vote: 1 });
    summaries[0]!.answer.resolve({ ...adaSummary, username: 'bea', is_following: true });
    await late;
    await settle();
    expect(sync.vote('reply', row)).toMatchObject({ score: 2, my_vote: 0 });
    expect(sync.person('bea', ada, 'here').following).toBe(false);
    void sync.summary('bea');
    expect(summaries).toHaveLength(2);
  });

  it('ignores lists that started loading for the last account', () => {
    const { sync } = setup();
    sync.viewerChanged('first');
    const stamp = sync.stamp();
    sync.viewerChanged('second');
    sync.seenVotes('reply', [{ ...row, my_vote: 1 }], stamp);
    sync.seenPerson('ada', { ...ada, following: true }, stamp);
    expect(sync.vote('reply', { ...row, my_vote: -1 }).my_vote).toBe(-1);
    expect(sync.person('ada', ada, 'here').following).toBe(false);
  });

  it('keeps everything when the same account signs in again', () => {
    const { sync } = setup();
    sync.viewerChanged('first');
    sync.seenPerson('ada', { ...ada, following: true }, sync.stamp());
    sync.viewerChanged('first');
    expect(sync.person('ada', ada, 'here').following).toBe(true);
  });

  it('tells subscribers when something changes', () => {
    const { sync } = setup();
    let calls = 0;
    const stop = sync.subscribe(() => (calls += 1));
    sync.castVote('reply', row, 1);
    sync.seenVotes('reply', [{ ...row, score: 2 }], 0);
    stop();
    sync.viewerChanged('someone');
    expect(calls).toBe(1);
  });
});
