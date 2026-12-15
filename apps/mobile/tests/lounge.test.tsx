import { beforeEach, describe, expect, test } from '@jest/globals';
import { act, fireEvent, render, screen, within } from '@testing-library/react-native';
import AuthorSheet from '@/components/lounge/AuthorSheet';
import Discussion from '@/components/lounge/Discussion';
import LoungeFeed from '@/components/lounge/LoungeFeed';
import ProfileView from '@/components/ProfileView';
import { sync } from '@/lib/sync';
import { ada, bea, page, post, profile, reply, summary } from './fixtures';
import { server, session } from './fakeServer';

const REPLIES = /\/posts\/p1\/replies\/\?/;
const FEED = /^\/api\/v1\/lounge\/\?/;

// The real sign-in tells the shared store first; the fake one does the same.
function signIn(id: string | null) {
  sync.viewerChanged(id);
  session.user = id ? { id, profile: { username: id } } : null;
}

function serve(change: { post?: ReturnType<typeof post> } = {}) {
  server.route('GET', /\/lounge\/posts\/p1\/$/, () => change.post ?? post());
  server.route('GET', /\/users\/ada\/summary\/$/, () => summary(ada));
  server.route('GET', /\/users\/bea\/summary\/$/, () => summary(bea));
}

async function openDiscussion(replies = [reply()]) {
  await render(<Discussion postId="p1" />);
  await server.answer('GET', REPLIES, page(replies));
}

const replyVotes = () => screen.getByLabelText(/votes for this reply$/);
const postVotes = () => screen.getByLabelText(/votes for Show me your foils$/);

beforeEach(() => {
  server.reset();
  signIn(null);
  signIn('me');
});

describe('votes', () => {
  test('a reply vote survives changing the sort while it is saving', async () => {
    serve();
    await openDiscussion();
    await fireEvent.press(within(replyVotes()).getByLabelText('Upvote'));
    await fireEvent.press(screen.getByRole('radio', { name: 'New' }));
    await server.answer('POST', /\/replies\/r1\/vote\/$/, { score: 3, my_vote: 1 });
    // Read before the vote was saved, so it still has the old count.
    await server.answer('GET', /sort=new/, page([reply()]));
    expect(replyVotes().props.accessibilityLabel).toBe('3 votes for this reply');
  });

  test('a quick change of mind is not ignored and the last tap wins', async () => {
    serve();
    await openDiscussion();
    await fireEvent.press(within(postVotes()).getByLabelText('Upvote'));
    await fireEvent.press(within(postVotes()).getByLabelText('Downvote'));
    expect(postVotes().props.accessibilityLabel).toBe('4 votes for Show me your foils');
    await server.answer('POST', /\/posts\/p1\/vote\/$/, { score: 6, my_vote: 1 });
    await server.answer('POST', /\/posts\/p1\/vote\/$/, { score: 4, my_vote: -1 });
    expect(postVotes().props.accessibilityLabel).toBe('4 votes for Show me your foils');
    const votes = server.log.filter((call) => /\/posts\/p1\/vote\/$/.test(call.path));
    expect(votes.at(-1)?.body).toEqual({ value: -1 });
  });

  test('refreshing the feed while a vote saves keeps the vote', async () => {
    serve();
    const view = await render(
      <>
        <LoungeFeed />
        <Discussion postId="p1" />
      </>,
    );
    await server.answer('GET', FEED, { ...page([post()]), enabled: true, subscriber: false });
    await server.answer('GET', REPLIES, page([]));
    await fireEvent.press(within(postVotes()).getByLabelText('Upvote'));
    await act(async () => {
      const [list] = view.container.queryAll((node) => Boolean(node.props.refreshControl));
      (list!.props.refreshControl as { props: { onRefresh: () => void } }).props.onRefresh();
    });
    await server.answer('POST', /\/posts\/p1\/vote\/$/, { score: 6, my_vote: 1 });
    await server.answer('GET', FEED, { ...page([post()]), enabled: true, subscriber: false });
    expect(screen.getByLabelText(/^Show me your foils, by Ada, 6 votes/)).toBeTruthy();
  });

  test('a failed reply vote rolls back and says why', async () => {
    serve();
    await openDiscussion();
    await fireEvent.press(within(replyVotes()).getByLabelText('Upvote'));
    await server.fail('POST', /\/replies\/r1\/vote\/$/, 'Could not reach the server.');
    expect(replyVotes().props.accessibilityLabel).toBe('2 votes for this reply');
    expect(screen.getByText('Could not reach the server.')).toBeTruthy();
  });

  test('changing the sort after loading more replies asks once', async () => {
    serve();
    await render(<Discussion postId="p1" />);
    await server.answer('GET', REPLIES, page([reply()], 'next'));
    await fireEvent.press(screen.getByRole('button', { name: 'More replies' }));
    await server.answer('GET', /page=2&sort=top/, page([reply({ id: 'r2' })]));
    await fireEvent.press(screen.getByRole('radio', { name: 'New' }));
    await server.answer('GET', /page=1&sort=new/, page([reply()]));
    expect(server.log.filter((call) => /sort=new/.test(call.path))).toHaveLength(1);
  });

  test("other people's votes still come through once mine is saved", async () => {
    serve();
    await openDiscussion();
    await fireEvent.press(within(replyVotes()).getByLabelText('Upvote'));
    await server.answer('POST', /\/replies\/r1\/vote\/$/, { score: 3, my_vote: 1 });
    await fireEvent.press(screen.getByRole('radio', { name: 'New' }));
    await server.answer('GET', /sort=new/, page([reply({ score: 7, my_vote: 1 })]));
    expect(replyVotes().props.accessibilityLabel).toBe('7 votes for this reply');
  });
});

describe('follows', () => {
  test("following from a reply author's sheet updates the post header", async () => {
    serve();
    await openDiscussion([reply({ author: ada, is_op: true })]);
    expect(screen.getAllByText('Follow')).toHaveLength(1);
    await fireEvent.press(screen.getAllByText('Ada')[1]!);
    await screen.findByText('4');
    await fireEvent.press(screen.getAllByRole('button', { name: 'Follow' }).at(-1)!);
    await server.answer('POST', /\/users\/ada\/follow\/$/, { following: true, follower_count: 5 });
    expect(screen.getByText('Following')).toBeTruthy();
    await fireEvent.press(screen.getByLabelText('Close'));
    expect(screen.queryByText('Follow')).toBeNull();
  });

  test('a failed follow shows its error only where it was tapped', async () => {
    serve();
    await openDiscussion([reply({ author: ada, is_op: true })]);
    await fireEvent.press(screen.getAllByText('Ada')[1]!);
    await screen.findByText('4');
    await fireEvent.press(screen.getAllByRole('button', { name: 'Follow' }).at(-1)!);
    await server.fail('POST', /\/users\/ada\/follow\/$/, 'Could not follow Ada.');
    expect(screen.getAllByText('Could not follow Ada.')).toHaveLength(1);
    await fireEvent.press(screen.getByLabelText('Close'));
    expect(screen.queryByText('Could not follow Ada.')).toBeNull();
  });

  test("switching accounts does not reuse the last account's answers", async () => {
    const cy = { ...ada, username: 'cy', display_name: 'Cy' };
    const SUMMARY = /\/users\/cy\/summary\/$/;
    const view = await render(<AuthorSheet username="cy" onClose={() => undefined} />);
    await server.answer('GET', SUMMARY, summary(cy, { is_following: true }));
    expect(screen.getByRole('button', { name: 'Following' })).toBeTruthy();
    await view.unmount();
    signIn('someone-else');
    await render(<AuthorSheet username="cy" onClose={() => undefined} />);
    await server.answer('GET', SUMMARY, summary(cy));
    expect(screen.getByRole('button', { name: 'Follow' })).toBeTruthy();
  });

  test('following on a profile shows up in the Lounge', async () => {
    await render(
      <>
        <ProfileView profile={profile(ada)} />
        <AuthorSheet username="ada" onClose={() => undefined} />
      </>,
    );
    await server.answer('GET', /\/users\/ada\/summary\/$/, summary(ada));
    await fireEvent.press(screen.getAllByRole('button', { name: 'Follow' })[0]!);
    await server.answer('POST', /\/users\/ada\/follow\/$/, { following: true, follower_count: 5 });
    expect(screen.getAllByRole('button', { name: 'Following' })).toHaveLength(2);
    expect(screen.queryByRole('button', { name: 'Follow' })).toBeNull();
  });
});
