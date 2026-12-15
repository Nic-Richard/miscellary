'use client';

import Link from 'next/link';
import { Fragment, useCallback, useEffect, useMemo, useState } from 'react';
import { setRemovalNotice, setReviewNotice } from '@miscellary/shared';
import type { Notification, NotificationKind } from '@miscellary/shared';
import PageHeader from '@/components/PageHeader';
import { NOTICE_EVENT } from '@/components/Nav';
import Sheet, { Empty } from '@/components/Sheet';
import { useAuth } from '@/lib/auth';
import { useRequireAccount } from '@/lib/requireAccount';
import { getNotifications, markNotificationsRead } from '@/lib/social';
import { timeAgo } from '@/lib/time';
import ui from '@/components/ui.module.css';
import styles from './page.module.css';
import SupporterEmblem from '@/components/SupporterEmblem';

const HEART =
  'M12 20.4 4.2 12.8a4.6 4.6 0 0 1 0-6.6 4.6 4.6 0 0 1 6.5 0l1.3 1.3 1.3-1.3a4.6 4.6 0 0 1 6.5 0 4.6 4.6 0 0 1 0 6.6Z';

const MARKS: Record<NotificationKind, string> = {
  set_like: HEART,
  card_like: HEART,
  set_comment: 'M4 5h16v11H9l-5 4Z',
  comment_reply: 'M9 8 4 12l5 4M4 12h9a6 6 0 0 1 6 6',
  follow:
    'M12 11a3.4 3.4 0 1 0 0-7 3.4 3.4 0 0 0 0 7Zm-6 9c0-3.6 2.7-5.6 6-5.6s6 2 6 5.6M18 4v5m2.5-2.5h-5',
  lounge_reply: 'M9 8 4 12l5 4M4 12h9a6 6 0 0 1 6 6',
  lounge_mention: 'M16 12a4 4 0 1 1-1.2-2.9M16 8v5a2.5 2.5 0 0 0 5 0v-1a9 9 0 1 0-3.5 7.1',
  set_removed: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18ZM9 9l6 6m0-6-6 6',
  set_review:
    'M3 12s3.5-6.5 9-6.5 9 6.5 9 6.5-3.5 6.5-9 6.5S3 12 3 12Zm9 2.6a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2Z',
};

const FILLED: NotificationKind[] = ['set_like', 'card_like'];

const FILTERS: { value: 'all' | NotificationKind; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'set_like', label: 'Set likes' },
  { value: 'card_like', label: 'Card likes' },
  { value: 'set_comment', label: 'Comments' },
  { value: 'comment_reply', label: 'Replies' },
  { value: 'follow', label: 'Followers' },
  { value: 'lounge_reply', label: 'Lounge' },
  { value: 'lounge_mention', label: 'Mentions' },
  { value: 'set_removed', label: 'Removals' },
  { value: 'set_review', label: 'Reviews' },
];

function describe(n: Notification): { text: string; href: string | null } {
  const set = n.set_title ?? 'a set';
  const setHref = n.set_slug ? `/sets/${n.set_slug}` : null;
  switch (n.kind) {
    case 'set_like':
      return { text: `liked ${set}`, href: setHref };
    case 'card_like':
      return { text: `liked ${n.card_title ?? 'a card'} in ${set}`, href: setHref };
    case 'set_comment':
      return { text: `commented on ${set}`, href: setHref };
    case 'comment_reply':
      return { text: `replied to you on ${set}`, href: setHref };
    case 'follow':
      return { text: 'started following you', href: n.actor ? `/users/${n.actor.username}` : null };
    case 'lounge_reply':
      return {
        text: `replied in ${n.lounge_post_title ? `“${n.lounge_post_title}”` : 'a discussion'}`,
        href: n.lounge_post_id ? `/lounge/${n.lounge_post_id}` : null,
      };
    case 'lounge_mention':
      return {
        text: `mentioned you in ${n.lounge_post_title ? `“${n.lounge_post_title}”` : 'the Lounge'}`,
        href: n.lounge_post_id ? `/lounge/${n.lounge_post_id}` : null,
      };
    case 'set_removed':
      return { text: setRemovalNotice(n).text, href: null };
    case 'set_review':
      return {
        text: setReviewNotice(n),
        href: (n.detail as { hidden?: boolean }).hidden ? null : setHref,
      };
  }
}

function dayGroup(iso: string): string {
  const day = new Date(iso);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const days = Math.floor((today.getTime() - new Date(day).setHours(0, 0, 0, 0)) / 86_400_000);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return 'This week';
  return 'Earlier';
}

function Row({ notification }: { notification: Notification }) {
  const { text, href } = describe(notification);
  const actor = notification.actor;
  const kind = notification.kind;
  const object = notification.card_image ?? notification.set_pack_image;
  const notes = kind === 'set_removed' ? setRemovalNotice(notification).lines : [];

  const body = (
    <>
      <span className={styles.who} aria-hidden="true">
        <span className={styles.monogram}>
          {actor ? (actor.display_name || actor.username)[0]?.toUpperCase() : 'M'}
        </span>
        <span className={`${styles.mark} ${FILLED.includes(kind) ? styles.markLike : ''}`}>
          <svg viewBox="0 0 24 24">
            <path d={MARKS[kind]} />
          </svg>
        </span>
      </span>

      <span className={styles.line}>
        <span className={styles.said}>
          <strong>
            {actor ? actor.display_name || `@${actor.username}` : 'Miscellary'}
            {actor ? <SupporterEmblem tier={actor.supporter_tier} /> : null}
          </strong>{' '}
          {text}
        </span>
        {notification.comment_body || notification.lounge_reply_body ? (
          <q className={styles.quote}>
            {notification.comment_body || notification.lounge_reply_body}
          </q>
        ) : null}
        {notes.length ? (
          <ul className={styles.notes}>
            {notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        ) : null}
        <time className={styles.when} dateTime={notification.created_at}>
          {timeAgo(notification.created_at)}
        </time>
      </span>

      {object ? (
        <span
          className={`${styles.object} ${notification.card_image ? styles.objectCard : styles.objectPack}`}
          aria-hidden="true"
        >
          <img src={object} alt="" loading="lazy" draggable={false} />
        </span>
      ) : (
        <span className={styles.object} />
      )}
    </>
  );

  return (
    <li className={`${styles.row} ${notification.read ? '' : styles.unread}`}>
      {href ? (
        <Link href={href} className={styles.link}>
          {body}
        </Link>
      ) : (
        <span className={styles.link}>{body}</span>
      )}
    </li>
  );
}

export default function NotificationsPage() {
  const { user, loading } = useAuth();
  useRequireAccount();
  const [rows, setRows] = useState<Notification[] | null>(null);
  const [unread, setUnread] = useState(0);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<'all' | NotificationKind>('all');
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getNotifications()
      .then((result) => {
        setRows(result.results);
        setUnread(result.unread);
        setTotal(result.count);
        setMore(result.next !== null);
        setPage(1);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  function loadMore() {
    const next = page + 1;
    setBusy(true);
    getNotifications(next)
      .then((result) => {
        setRows((current) => [...(current ?? []), ...result.results]);
        setMore(result.next !== null);
        setPage(next);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  }

  useEffect(() => {
    if (!user) return;
    load();
  }, [user, load]);

  const counts = useMemo(() => {
    const tally = { all: rows?.length ?? 0 } as Record<'all' | NotificationKind, number>;
    for (const f of FILTERS) if (f.value !== 'all') tally[f.value] = 0;
    for (const row of rows ?? []) tally[row.kind] += 1;
    return tally;
  }, [rows]);

  const shown = useMemo(
    () => (filter === 'all' ? (rows ?? []) : (rows ?? []).filter((r) => r.kind === filter)),
    [rows, filter],
  );

  async function markAll() {
    setRows((current) => current?.map((r) => ({ ...r, read: true })) ?? null);
    setUnread(0);
    try {
      await markNotificationsRead();
      window.dispatchEvent(new Event(NOTICE_EVENT));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not mark those as read.');
      load();
    }
  }

  if (loading || !user) return <p className={ui.muted}>Loading…</p>;

  return (
    <div className={styles.page}>
      <PageHeader
        title="Notifications"
        description={unread > 0 ? `${unread} unread` : 'All caught up'}
        actions={
          unread > 0 ? (
            <button type="button" className={ui.btnQuiet} onClick={() => void markAll()}>
              Mark all read
            </button>
          ) : null
        }
      />
      {error ? <p className={ui.error}>{error}</p> : null}

      <div className={styles.layout}>
        <Sheet className={styles.filterSheet}>
          <nav className={styles.filters} aria-label="Show">
            {FILTERS.filter((f) => f.value === 'all' || counts[f.value] > 0).map((f) => (
              <button
                key={f.value}
                type="button"
                aria-pressed={filter === f.value}
                className={styles.filter}
                onClick={() => setFilter(f.value)}
              >
                {f.label}
                <span>{counts[f.value]}</span>
              </button>
            ))}
          </nav>
        </Sheet>
        <Sheet>
          {rows === null ? (
            <Empty icon="cards">Loading…</Empty>
          ) : (
            <>
              {shown.length === 0 ? (
                <Empty
                  icon="cards"
                  action={
                    filter === 'all' ? (
                      <Link className={ui.btnOutline} href="/sets">
                        Browse sets
                      </Link>
                    ) : (
                      <button type="button" className={ui.action} onClick={() => setFilter('all')}>
                        Show everything
                      </button>
                    )
                  }
                >
                  {filter === 'all'
                    ? 'Nothing yet. You will hear when someone likes or comments on a set of yours, follows you, or replies to or mentions you.'
                    : 'Nothing of that kind yet.'}
                </Empty>
              ) : (
                <ul className={styles.rows}>
                  {shown.map((n, index) => {
                    const group = dayGroup(n.created_at);
                    const first = index === 0 || dayGroup(shown[index - 1]!.created_at) !== group;
                    return (
                      <Fragment key={n.id}>
                        {first && <li className={styles.day}>{group}</li>}
                        <Row notification={n} />
                      </Fragment>
                    );
                  })}
                </ul>
              )}
              {more ? (
                <button type="button" className={styles.more} disabled={busy} onClick={loadMore}>
                  {busy ? 'Loading…' : `Show older (${total - (rows?.length ?? 0)} further back)`}
                </button>
              ) : null}
            </>
          )}
        </Sheet>
      </div>
    </div>
  );
}
