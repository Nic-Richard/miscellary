import { describe, expect, it } from 'vitest';
import type { Notification } from './api';
import { setRemovalNotice } from './notices';

const base = {
  kind: 'set_removed',
  actor: null,
  set_title: 'Pocket Geology',
} as Notification;

describe('Set removal notices', () => {
  it('tells a collector only what happened to them', () => {
    const notice = setRemovalNotice({
      ...base,
      detail: { units_per_star: 1000, copies: 1, trades: 2, refunded_units: 30500 },
    });
    expect(notice.text).toBe('removed Pocket Geology for breaking the Terms of Service');
    expect(notice.lines).toEqual([
      '1 copy left your collection.',
      `${(30.5).toLocaleString()} tickets returned for the packs you bought.`,
      '2 pending trades cancelled.',
    ]);
  });

  it('gives the creator the reason and what was taken back', () => {
    const notice = setRemovalNotice({
      ...base,
      detail: {
        units_per_star: 1000,
        creator: true,
        reason: 'Stolen photos.',
        reversed_units: 6000,
      },
    });
    expect(notice.text).toBe('removed your set Pocket Geology for breaking the Terms of Service');
    expect(notice.lines[0]).toBe('Reason: Stolen photos.');
    expect(notice.lines[1]).toMatch(/^The 6 tickets it earned you were taken back\./);
  });
});
