'use client';

import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import type { BadgeStyle, Creator, UserSummary } from '@miscellary/shared';
import { cardCode } from '@miscellary/shared';
import Avatar from '@/components/Avatar';
import CardPreview from '@/components/CardPreview';
import PersonLink from '@/components/PersonLink';
import { useAuth } from '@/lib/auth';
import { followState, useSync } from '@/lib/sync';
import ui from '@/components/ui.module.css';
import styles from './Lounge.module.css';
import SupporterEmblem from '@/components/SupporterEmblem';

const OPEN_DELAY = 350;

export default function AuthorName({
  person,
  badge,
  avatarSize = 28,
  className,
}: {
  person: Creator | null;
  badge: BadgeStyle;
  avatarSize?: number;
  className?: string;
}) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [summary, setSummary] = useState<UserSummary | null>(null);
  const sync = useSync();
  const timer = useRef<number>(0);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  if (!person) return <span className={`${styles.who} ${className ?? ''}`}>Deleted collector</span>;
  const name = person.display_name || person.username;

  function show() {
    if (!person || person.deleted) return;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      setOpen(true);
      void sync
        .summary(person.username)
        .then(setSummary)
        .catch(() => setOpen(false));
    }, OPEN_DELAY);
  }

  function hide() {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(false), 150);
  }

  const follows = summary ? sync.person(summary.username, followState(summary), 'hover') : null;
  const featured = summary?.featured_card;
  return (
    <span
      className={`${styles.author} ${className ?? ''}`}
      onMouseEnter={show}
      onMouseLeave={hide}
      onFocus={show}
      onBlur={hide}
    >
      <PersonLink person={person} className={styles.who}>
        <Avatar person={person} badge={badge} size={avatarSize} />
        {name}
        <SupporterEmblem tier={person.supporter_tier} />
      </PersonLink>
      {open && summary && (
        <span className={styles.hoverCard} role="dialog" aria-label={`${name}'s profile`}>
          <span className={styles.hoverHead}>
            <Avatar person={summary} badge={summary.ring_style} size={40} />
            <span>
              <b>
                {summary.display_name || summary.username}
                <SupporterEmblem tier={summary.supporter_tier} months={summary.supporter_months} />
              </b>
              <small>Collecting since {new Date(summary.created_at).getFullYear()}</small>
            </span>
          </span>
          {featured && (
            <span className={styles.featured}>
              <span className={styles.featuredCard}>
                <CardPreview
                  title={featured.title}
                  rarity={featured.rarity}
                  imageUrl={featured.image?.url ?? null}
                  templateKey={featured.template_key}
                  templateConfig={featured.template_config}
                  code={cardCode(featured.printed_set_code, featured.position, featured.set_total)}
                  printedText={featured.printed_text}
                  render={featured.render}
                  size="small"
                />
              </span>
              <span>
                <small>Featured card</small>
                <b>{featured.title}</b>
                <small>{featured.set_title}</small>
              </span>
            </span>
          )}
          <span className={styles.hoverStats}>
            <span>
              <b>{summary.card_count}</b> cards
            </span>
            <span>
              <b>{summary.set_count}</b> sets
            </span>
            <span>
              <b>{follows?.follower_count ?? summary.follower_count}</b> followers
            </span>
          </span>
          {user && follows && !summary.is_me && !follows.blocked && (
            <span className={styles.hoverActions}>
              <button
                type="button"
                className={`${follows.following ? ui.btnOutline : ui.btnPrimary} ${ui.btnSmall}`}
                onClick={() =>
                  sync.follow(summary.username, followState(summary), !follows.following, 'hover')
                }
              >
                {follows.following ? 'Following' : 'Follow'}
              </button>
              <Link
                href={`/trades/new?with=${summary.username}`}
                className={`${ui.btnOutline} ${ui.btnSmall}`}
              >
                Offer a trade
              </Link>
              {follows.error && (
                <small role="alert" className={ui.error}>
                  {follows.error}
                </small>
              )}
            </span>
          )}
        </span>
      )}
    </span>
  );
}
