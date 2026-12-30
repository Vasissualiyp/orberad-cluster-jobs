// The badge on an agent's card, the chip in its chat's header and the filter field `cluster:`.

import { h } from './dom.js';
import { badgeText, chipPath, chipText } from './jobslogic.js';

export const cardBadge = (data) => (card) => {
  const found = badgeText(data.counts()[card.ref]);
  if (!found) return null;
  const tone = found.cls === 'bad' ? 'error' : 'info';
  return { text: found.text, tone, label: found.label };
};

export const chatChip = (data, sdk) => (el, ctx) => {
  const chip = h('button', {
    type: 'button',
    class: 'cj-chip',
    'data-testid': 'jobs-chip',
    title: 'The cluster jobs of this agent',
    onclick: () => sdk.nav.go(chipPath(ctx.ref)),
  });
  function paint() {
    const found = chipText(data.counts()[ctx.ref]);
    if (!found) {
      chip.remove();
      return;
    }
    chip.textContent = found.text;
    chip.classList.toggle('bad', found.cls === 'bad');
    if (!chip.isConnected) el.append(chip);
  }
  const stop = data.subscribe(paint);
  paint();
  return { update: paint, destroy: stop };
};

export const clusterField = (data) => ({
  name: 'cluster',
  values: () => ['any', ...data.clusters().map((c) => c.cluster)],
  match(card, value) {
    const found = data.counts()[card.ref];
    if (!found) return false;
    const wanted = String(value).toLowerCase();
    if (wanted === 'any') return found.clusters.length > 0;
    return found.clusters.some((name) => name.startsWith(wanted));
  },
});
