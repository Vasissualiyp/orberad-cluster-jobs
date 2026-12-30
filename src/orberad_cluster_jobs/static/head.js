// The header of a group of jobs: for a cluster its colour, freshness line, counts, capacity,
// refresh button and fold.

import { agentName, canAct, h } from './dom.js';
import * as L from './jobslogic.js';

const plural = (n, word) => `${n} ${word}`;

export function clusterHead(D, g, c) {
  if (!c) {
    const title = D.f.g === 'agent' && g.key !== '-' ? agentName(D.sdk, g.key) : g.title;
    return h(
      'div',
      { class: 'cj-ghead plain' },
      h('b', { text: title }),
      h('span', { class: 'muted cj-counts', text: String(g.rows.length) }),
    );
  }
  const now = D.data.now();
  const folded = D.folded.has(c.cluster);
  const counts = c.counts || {};
  const said = [
    plural(counts.running || 0, 'running'),
    plural(counts.pending || 0, 'pending'),
    counts.failed24 ? plural(counts.failed24, 'failed') : '',
  ];
  const capacity = ['nodes', 'cpus', 'gpus']
    .filter((key) => c.capacity?.[key])
    .map((key) => `${key} ${c.used?.[key] ?? 0}/${c.capacity[key]}`);
  const dot = h('i', { class: 'cj-colour', 'aria-hidden': 'true' });
  const colour = L.safeColour(c.colour);
  if (colour) dot.style.setProperty('--cj-colour', colour);
  const toggle = h(
    'button',
    {
      type: 'button',
      class: 'cj-toggle',
      'aria-expanded': String(!folded),
      onclick: () => D.toggleFold(c.cluster),
    },
    h('span', { class: 'cj-fold', 'aria-hidden': 'true', text: folded ? '▸' : '▾' }),
    dot,
    h('b', { text: c.label || c.cluster }),
  );
  return h(
    'div',
    { class: 'cj-ghead' + (c.stale ? ' stale' : ''), 'data-testid': `jobs-cluster-${c.cluster}` },
    toggle,
    h('span', {
      class: 'cj-fresh' + (c.stale ? ' bad' : c.ok_ts ? '' : ' none'),
      'data-testid': `jobs-fresh-${c.cluster}`,
      text: L.staleLabel(c, now) + (c.truncated ? ' · list cut short' : ''),
    }),
    h('span', { class: 'muted cj-counts', text: said.filter(Boolean).join(' · ') }),
    capacity.length ? h('span', { class: 'muted cj-capacity', text: capacity.join(' · ') }) : null,
    h('span', { class: 'cj-spacer' }),
    canAct(D.sdk) ? refreshButton(D, c, now) : null,
  );
}

function refreshButton(D, c, now) {
  const spin = D.refreshing.has(c.cluster);
  const until = L.epoch(c.throttled_until);
  const throttled = until != null && until > now;
  return h(
    'button',
    {
      class: 'btn icon-btn cj-refresh' + (spin ? ' spin' : ''),
      type: 'button',
      'data-testid': `jobs-refresh-${c.cluster}`,
      disabled: spin || throttled,
      'aria-label': `Refresh ${c.label || c.cluster}`,
      title: throttled ? `${c.cluster} was just polled` : `Poll ${c.cluster} now`,
      onclick: (e) => D.refresh([c.cluster], e),
    },
    D.sdk.ui.icon('refresh'),
  );
}
