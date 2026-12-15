'use client';

import { useRouter } from 'next/navigation';
import type { VoteKind, VoteState } from '@miscellary/shared';
import { useAuth } from '@/lib/auth';
import { useSync } from '@/lib/sync';
import styles from './Lounge.module.css';

export default function VoteControl({
  kind,
  item,
  label,
  compact = false,
  disabled = false,
}: {
  kind: VoteKind;
  item: { id: string } & VoteState;
  label: string;
  compact?: boolean;
  disabled?: boolean;
}) {
  const { user } = useAuth();
  const router = useRouter();
  const sync = useSync();
  const state = sync.vote(kind, item);

  function cast(value: 1 | -1) {
    if (!user) {
      router.push(`/login?next=${encodeURIComponent(window.location.pathname)}`);
      return;
    }
    sync.castVote(kind, item, state.my_vote === value ? 0 : value);
  }

  return (
    <div
      className={`${styles.vote} ${compact ? styles.voteCompact : ''}`}
      role="group"
      aria-label={`Votes for ${label}`}
    >
      <button
        type="button"
        aria-label="Upvote"
        aria-pressed={state.my_vote === 1}
        disabled={disabled}
        onClick={() => cast(1)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 4 4 14h5v6h6v-6h5Z" />
        </svg>
      </button>
      <b aria-live="polite">{state.score}</b>
      <button
        type="button"
        aria-label="Downvote"
        aria-pressed={state.my_vote === -1}
        disabled={disabled}
        onClick={() => cast(-1)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 20 4 10h5V4h6v6h5Z" />
        </svg>
      </button>
    </div>
  );
}
