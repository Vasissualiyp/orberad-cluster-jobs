// The bar over the jobs: search, state, grouping, the filters sheet and the column picker. It
// stays while the tables are drawn again, so that a search box keeps its focus.

import { agentName, clear, h, save } from './dom.js';
import * as L from './jobslogic.js';

const SEARCH_MS = 200;
const FACETS = ['cluster', 'account', 'queue', 'agent', 'project'];

export const activeFilters = (f) => FACETS.filter((key) => f[key]).length;

function select(label, value, options, onchange, testid) {
  const list = h(
    'select',
    { class: 'cj-select', 'data-testid': testid, onchange: (e) => onchange(e.target.value) },
    options.map(([v, text]) => h('option', { value: v, text })),
  );
  list.value = value;
  return h('label', { class: 'cj-sel' }, h('span', { class: 'muted', text: label }), list);
}

const groupSelect = (D) =>
  select(
    'Group by',
    D.f.g,
    L.GROUPS.map((g) => [g, g]),
    (g) => D.setFilter({ g }),
    'jobs-group',
  );

export function createControls(D, { refreshAll }) {
  const search = h('input', {
    class: 'cj-search',
    type: 'search',
    placeholder: 'id, name, path…',
    'aria-label': 'Search jobs',
    'data-testid': 'jobs-search',
    oninput: () => {
      clearTimeout(search.timer);
      search.timer = setTimeout(() => D.setFilter({ q: search.value }), SEARCH_MS);
    },
  });
  const states = h(
    'div',
    { class: 'cj-states', role: 'group', 'aria-label': 'State' },
    L.STATES.map((state) =>
      h('button', {
        type: 'button',
        'data-state': state,
        'data-testid': `jobs-state-${state}`,
        text: state,
        onclick: () => D.setFilter({ state }),
      }),
    ),
  );
  const group = h('div', { class: 'cj-groupby' });
  const count = h('span', {});
  const filters = h(
    'button',
    {
      type: 'button',
      class: 'btn',
      'data-testid': 'jobs-filters',
      onclick: () => openFilters(D),
    },
    D.sdk.ui.icon('filter'),
    count,
  );
  const columns = h('button', {
    type: 'button',
    class: 'btn cj-columns',
    'data-testid': 'jobs-columns',
    text: 'Columns',
    onclick: () => columnPicker(D),
  });
  const refresh = refreshAll
    ? h(
        'button',
        {
          type: 'button',
          class: 'btn icon-btn',
          'data-testid': 'jobs-refresh-all',
          'aria-label': 'Refresh all clusters',
          onclick: (e) => D.refresh(null, e),
        },
        D.sdk.ui.icon('refresh'),
      )
    : null;
  const el = h('div', { class: 'cj-bar' }, search, states, group, filters, columns, refresh);

  return {
    el,
    update() {
      if (document.activeElement !== search) search.value = D.f.q;
      for (const button of states.children) {
        button.setAttribute('aria-pressed', String(button.dataset.state === D.f.state));
      }
      if (!group.contains(document.activeElement)) clear(group, groupSelect(D));
      const active = activeFilters(D.f);
      count.textContent = active ? `Filters (${active})` : 'Filters';
    },
  };
}

/** The menu of one facet: each value with the number of jobs it would leave. */
function facet(D, key, label, jobs) {
  const rest = { ...D.f, [key]: '' };
  const found = L.facets(jobs.filter((j) => L.matches(j, rest, D.data.now())));
  const named = key === 'agent' ? (ref) => agentName(D.sdk, ref) : (value) => value;
  const options = [
    ['', 'any'],
    ...found[key].map(([value, n]) => [value, `${named(value)} (${n})`]),
  ];
  if (key === 'agent') options.push(['none', `unattributed (${found.unattributed})`]);
  if (D.f[key] && !options.some(([value]) => value === D.f[key])) {
    options.push([D.f[key], `${named(D.f[key])} (0)`]);
  }
  return select(
    label,
    D.f[key],
    options,
    (value) => D.setFilter({ [key]: value }),
    `jobs-filter-${key}`,
  );
}

function openFilters(D) {
  const box = h('div', { class: 'cj-filters' });
  let sheet = null;
  function fill() {
    const jobs = D.data.get()?.jobs || [];
    const labels = ['Cluster', 'Account', 'Queue', 'Agent', 'Project'];
    clear(
      box,
      FACETS.map((key, i) => facet(D, key, labels[i], jobs)),
      D.compact ? groupSelect(D) : null,
      h(
        'div',
        { class: 'cj-actions' },
        h('button', {
          type: 'button',
          class: 'btn',
          text: 'Clear',
          onclick: () => {
            D.setFilter(Object.fromEntries(FACETS.map((key) => [key, ''])));
            fill();
          },
        }),
        h('button', {
          type: 'button',
          class: 'btn primary',
          text: 'Done',
          onclick: () => sheet.close(),
        }),
      ),
    );
  }
  box.addEventListener('change', () => fill());
  fill();
  sheet = D.sdk.ui.sheet('Filters', box);
}

function columnPicker(D) {
  const box = h(
    'div',
    { class: 'cj-cols' },
    L.COLUMNS.map(([key, label]) =>
      h(
        'label',
        { class: 'cj-col' },
        h('input', {
          type: 'checkbox',
          checked: D.cols.includes(key),
          onchange: (e) => {
            const on = (c) => (c === key ? e.target.checked : D.cols.includes(c));
            D.cols = L.COLUMNS.map((c) => c[0]).filter(on);
            save('cols', D.cols);
            D.redraw();
          },
        }),
        h('span', { text: label }),
      ),
    ),
  );
  D.sdk.ui.sheet('Columns', box);
}
