import type { Notification, SetRemovalDetail } from './api';
import { starAmount } from './membership';

function count(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function setReviewNotice(n: Notification): string {
  const set = n.set_title ?? 'your set';
  return (n.detail as { hidden?: boolean }).hidden
    ? `hid your set ${set} while a report is reviewed. Collectors keep their copies but can't trade them until it's back.`
    : `made your set ${set} visible again after reviewing a report`;
}

export function setRemovalNotice(n: Notification): { text: string; lines: string[] } {
  const detail = n.detail as SetRemovalDetail;
  const set = n.set_title ?? 'a set';
  const tickets = (units: number) => `${starAmount(units, detail.units_per_star)} tickets`;
  const lines: string[] = [];
  if (detail.reason) lines.push(`Reason: ${detail.reason}`);
  if (detail.copies) lines.push(`${count(detail.copies, 'copy', 'copies')} left your collection.`);
  if (detail.refunded_units) {
    lines.push(`${tickets(detail.refunded_units)} returned for the packs you bought.`);
  }
  if (detail.bonus_packs) {
    lines.push(`${count(detail.bonus_packs, 'bonus pack', 'bonus packs')} returned to you.`);
  }
  if (detail.trades) {
    lines.push(`${count(detail.trades, 'pending trade', 'pending trades')} cancelled.`);
  }
  if (detail.reversed_units) {
    lines.push(
      `The ${tickets(detail.reversed_units)} it earned you were taken back. If that leaves you owing tickets, you can't trade or spend tickets until it's paid off.`,
    );
  }
  return {
    text: detail.creator
      ? `removed your set ${set} for breaking the Terms of Service`
      : `removed ${set} for breaking the Terms of Service`,
    lines,
  };
}
