// The same jobs as cards, on a phone and in a narrow tile: state, id and name; queue, size, when
// and what is left; the agent, the account, and the cluster when the cards are not grouped by it.

import { h } from './dom.js';
import * as L from './jobslogic.js';
import { agentChip, armDrag, pressable, rowClass, stateDot, stateWord } from './table.js';

function card(D, j, c, sub) {
  const now = D.data.now();
  const left = L.leftText(j, c, now);
  const when = [
    j.queue,
    L.sizeShort(j),
    L.whenText(j, now),
    left && j.state_class === 'running' ? `${left} left` : left,
  ];
  const el = h(
    'div',
    {
      class: `cj-card ${rowClass(j, c)}` + (sub ? ' sub' : ''),
      'data-testid': 'jobs-card',
      'data-key': j.key,
      role: 'button',
      ...pressable(D, j),
    },
    h(
      'div',
      { class: 'cj-l1' },
      stateDot(j),
      stateWord(j),
      h('b', { text: j.id }),
      h('span', { class: 'cj-clip', text: j.parse_error ? 'unparsed' : j.name || j.cmd || '' }),
    ),
    h('div', { class: 'cj-l2 muted', text: when.filter(Boolean).join(' · ') }),
    j.summary ? h('div', { class: 'cj-l2 muted', text: j.summary }) : null,
    h(
      'div',
      { class: 'cj-l3' },
      agentChip(D, j),
      j.account ? h('span', { class: 'muted', text: j.account }) : null,
      D.f.g === 'cluster' ? null : h('span', { class: 'muted', text: c?.label || j.cluster }),
    ),
  );
  return armDrag(D, el, j);
}

export function cards(D, g, clusters) {
  const out = [];
  for (const j of g.rows) {
    out.push(card(D, j, clusters[j.cluster], false));
    if (j.folded && D.open.has(j.key)) {
      for (const t of j.tasks) out.push(card(D, t, clusters[t.cluster], true));
    }
  }
  return h('div', { class: 'cj-cards' }, out);
}
