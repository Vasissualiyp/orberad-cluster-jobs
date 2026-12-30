// The table of a group of jobs on a wide screen: cells, sorting by the headers, folded arrays.

import { agentName, h } from './dom.js';
import * as L from './jobslogic.js';

const GLYPH_TONE = { '✓': 'sure', '≈': 'near', '?': 'guess' };

export const stateDot = (j) =>
  h('i', {
    class: `cj-dot c-${j.state_class}`,
    title: j.state + (j.reason ? ' - ' + j.reason : ''),
  });

export const stateWord = (j) =>
  h('span', { class: `cj-state c-${j.state_class}`, text: j.state || '?' });

/** Who a job belongs to: the agent's name and how it was found; a second chip for who tracks it
 * after a handoff. */
export function agentChip(D, j) {
  const a = j.agent;
  if (!a) return h('span', { class: 'muted cj-noagent', title: 'no registration or stamp' }, '-');
  const chip = (ref, ...more) =>
    h(
      'button',
      {
        class: 'cj-jchip',
        type: 'button',
        'data-testid': 'job-agent',
        title: more.length ? `${ref} · ${a.via}: ${a.why}` : `tracked by ${ref}`,
        onclick: (e) => {
          e.stopPropagation();
          D.sdk.nav.go(D.sdk.nav.agent(ref));
        },
      },
      h('span', { class: 'cj-who', text: agentName(D.sdk, ref) }),
      more,
    );
  const glyph = L.viaGlyph(a);
  const own = chip(a.ref, h('span', { class: `cj-via ${GLYPH_TONE[glyph]}`, text: glyph }));
  if (!j.tracked_by || j.tracked_by === a.ref) return own;
  return h(
    'span',
    { class: 'cj-track' },
    own,
    // the arrow stays with the one it points at
    h(
      'span',
      { class: 'cj-next' },
      h('span', { class: 'muted', 'aria-label': 'tracked by', text: '⇢' }),
      chip(j.tracked_by),
    ),
  );
}

/** A row or card is dragged with a mouse or pen: dropped on a message box it becomes
 * `@job:cluster/id`; a click still opens it. A finger scrolls and taps. */
export function armDrag(D, el, j) {
  el.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || event.pointerType === 'touch') return;
    if (event.target.closest('button')) return;
    const id = L.refKey(j);
    const label = String(j.name || j.id).slice(0, 60);
    const payload = { id, key: id, cluster: j.cluster, name: j.name || '', label };
    const ghost = () => h('div', { class: 'cj-ghost', text: `${j.cluster} ${j.id} ${label}` });
    D.sdk.dnd.start('job', payload, event, { ghost });
  });
  return el;
}

/** A click, Enter or Space on a row or card: an array folds open, a job shows its detail. */
export function pressable(D, j) {
  const press = () => (j.folded ? D.toggleArray(j.key) : D.openJob(j));
  let finger = false;
  return {
    tabindex: '0',
    onclick: press,
    onpointerdown: (e) => {
      finger = e.pointerType === 'touch';
    },
    // a finger held on it opens the detail, of an array that of its first task
    oncontextmenu: (e) => {
      if (!finger) return;
      e.preventDefault();
      D.openJob(j.folded ? j.tasks[0] : j);
    },
    onkeydown: (e) => {
      if (e.target !== e.currentTarget || (e.key !== 'Enter' && e.key !== ' ')) return;
      e.preventDefault();
      press();
    },
  };
}

const unverified = (j) =>
  j.verified === false
    ? h('span', {
        class: 'cj-tag',
        text: 'unverified',
        title: 'registered by an agent, not checked on the node',
      })
    : null;

const text = (cls, value) => h('td', { class: cls }, value || '');

const cell = {
  id: (D, j) =>
    h(
      'td',
      { class: 'cj-id' },
      j.folded
        ? h('button', {
            class: 'cj-fold',
            type: 'button',
            'aria-label': 'Show the tasks',
            'aria-expanded': String(D.open.has(j.key)),
            onclick: (e) => {
              e.stopPropagation();
              D.toggleArray(j.key);
            },
            text: D.open.has(j.key) ? '▾' : '▸',
          })
        : null,
      j.id,
    ),
  state: (_D, j) => h('td', { class: 'cj-statecell' }, stateDot(j), stateWord(j), unverified(j)),
  name: (_D, j) =>
    h(
      'td',
      { class: 'cj-name', title: j.name || j.raw || '' },
      h('div', { class: 'cj-clip', text: j.parse_error ? j.raw : j.name || j.cmd || '' }),
      j.parse_error ? h('div', { class: 'muted cj-small', text: 'unparsed' }) : null,
      j.summary ? h('div', { class: 'muted cj-small', text: j.summary }) : null,
    ),
  res: (_D, j) => text('cj-nowrap', L.resText(j)),
  part: (_D, j) => text('', j.queue),
  account: (_D, j) => text('', j.account),
  qos: (_D, j) => text('', j.qos),
  mem: (_D, j) => text('cj-nowrap', j.mem),
  when: (D, j) =>
    text('cj-when' + (j.state_class === 'pending' ? ' pend' : ''), L.whenText(j, D.data.now())),
  left: (D, j, c) => text('cj-nowrap', L.leftText(j, c, D.data.now())),
  submit: (D, j) => text('cj-nowrap', L.clockOf(j.submit, D.data.now())),
  agent: (D, j) => h('td', { class: 'cj-agentcell' }, agentChip(D, j)),
  project: (_D, j) => text('', j.project),
};

export const rowClass = (j, c) =>
  `c-${j.state_class}` + (c?.stale ? ' dim' : '') + (j.parse_error ? ' unparsed' : '');

function heading(D, [key, label]) {
  const [first, second] = D.sort;
  const own = first[0] === key;
  const sort = (e) => {
    D.sort = L.nextSort(D.sort, key, e.shiftKey);
    D.redraw();
  };
  const mark = own ? (first[1] > 0 ? ' ▲' : ' ▼') : second && second[0] === key ? ' △' : '';
  return h(
    'th',
    {
      'data-sort': key,
      'aria-sort': own ? (first[1] > 0 ? 'ascending' : 'descending') : 'none',
    },
    h('button', { type: 'button', text: label + mark, onclick: sort }),
  );
}

export function table(D, g, clusters) {
  const cols = L.COLUMNS.filter(([k]) => D.cols.includes(k));
  const row = (j, sub) => {
    const c = clusters[j.cluster];
    const el = h(
      'tr',
      {
        class: `cj-row ${rowClass(j, c)}` + (sub ? ' sub' : ''),
        'data-testid': 'jobs-row',
        'data-key': j.key,
        ...pressable(D, j),
      },
      cols.map(([k]) => cell[k](D, j, c)),
    );
    return armDrag(D, el, j);
  };
  const rows = [];
  for (const j of g.rows) {
    rows.push(row(j, false));
    if (j.folded && D.open.has(j.key)) for (const t of j.tasks) rows.push(row(t, true));
  }
  return h(
    'div',
    { class: 'cj-wrap' },
    h(
      'table',
      { class: 'cj-tbl' },
      h(
        'thead',
        {},
        h(
          'tr',
          {},
          cols.map((col) => heading(D, col)),
        ),
      ),
      h('tbody', {}, rows),
    ),
  );
}
