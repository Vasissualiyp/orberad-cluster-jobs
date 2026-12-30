// The Jobs view: the owner's jobs on every cluster, who submitted them, one table per cluster
// (cards on a phone or in a narrow tile). Data: the service `cluster-jobs.data`.

import { cards } from './cards.js';
import { createControls } from './controls.js';
import { openDetail } from './detail.js';
import { canAct, clear, copy, h, load, save } from './dom.js';
import { clusterHead } from './head.js';
import * as L from './jobslogic.js';
import { table } from './table.js';

const API = '/api/x/cluster-jobs';
const RELOAD_MS = 60000;
const SPIN_MS = 60000;
// cards instead of the table: on the page below a window of 900 px, in a tile by the tile's width
const NARROW_PAGE = '(max-width: 899px)';
const NARROW_TILE_PX = 720;
const SEEN = 500;

/** The view in `el`. `io`: `read()` the filter's query, `write(filter)` keeps it. */
function createView(el, data, sdk, io, { header }) {
  const D = {
    data,
    sdk,
    f: L.filterFromParams(io.read()),
    sort: L.DEFAULT_SORT,
    cols: load('cols', L.DEFAULT_COLS),
    folded: new Set(load('folded', [])),
    open: new Set(),
    refreshing: new Map(), // cluster -> {before: its poll_ts when asked, until: ms}
    compact: false,
    error: '',
    meta: null,
    timers: new Set(),
  };
  const body = h('div', { class: 'cj-body scroll', 'data-testid': 'jobs-page' });
  const top = h('div', { class: 'cj-top' });
  const blocks = h('div', { class: 'cj-blocks' });
  const controls = createControls(D, { refreshAll: !header });
  body.append(top, controls.el, blocks);
  el.classList.add('cj');
  if (header) el.append(pageHead(D));
  el.append(body);

  const later = (ms, fn) => {
    const timer = setTimeout(() => {
      D.timers.delete(timer);
      fn();
    }, ms);
    D.timers.add(timer);
  };

  D.setFilter = (patch) => {
    D.f = { ...D.f, ...patch };
    io.write(D.f);
    draw();
  };
  D.redraw = () => draw();
  D.rows = () => {
    const found = data.get()?.jobs || [];
    const jobs = found.filter((j) => L.matches(j, D.f, data.now()));
    return L.foldArrays(L.sortJobs(jobs, D.sort));
  };
  D.toggleFold = (cluster) => {
    if (!D.folded.delete(cluster)) D.folded.add(cluster);
    save('folded', [...D.folded]);
    draw();
  };
  D.toggleArray = (key) => {
    if (!D.open.delete(key)) D.open.add(key);
    draw();
  };
  D.openJob = (job) => openDetail(D, job);

  D.refresh = async (names, event) => {
    const rows = data.clusters();
    const wanted = names || rows.map((c) => c.cluster);
    for (const name of wanted) {
      const row = rows.find((c) => c.cluster === name);
      D.refreshing.set(name, { before: row?.poll_ts || '', until: Date.now() + SPIN_MS });
    }
    draw();
    later(SPIN_MS, draw);
    try {
      const via = event?.detail === 0 ? 'key' : 'click';
      const got = await sdk.api.post(`${API}/refresh`, { clusters: names }, { via });
      for (const { cluster, retry_s: wait } of got.throttled || []) {
        D.refreshing.delete(cluster);
        sdk.ui.toast(`${cluster} was just polled, wait ${wait} s`);
      }
    } catch (error) {
      for (const name of wanted) D.refreshing.delete(name);
      const text =
        error.status === 429
          ? 'Too many refreshes, wait a moment'
          : 'Refresh failed: ' + error.message;
      sdk.ui.toast(text, { tone: 'error' });
    }
    draw();
  };

  /** A refresh is over once the cluster says a newer poll, or after a minute. */
  function settle() {
    const rows = data.clusters();
    for (const [name, asked] of D.refreshing) {
      const row = rows.find((c) => c.cluster === name);
      const newer = row && row.poll_ts && row.poll_ts !== asked.before;
      // a queue cluster may be polled with its parent; one that left the view is done too
      if (!row || newer || Date.now() >= asked.until) D.refreshing.delete(name);
    }
  }
  function onChanged(event) {
    for (const c of event?.clusters || []) {
      const asked = D.refreshing.get(c.cluster);
      if (asked && c.poll_ts && c.poll_ts !== asked.before) D.refreshing.delete(c.cluster);
    }
    draw();
  }

  /** A button held back for a moment comes back by itself. */
  function wake() {
    const now = data.now();
    const ends = data
      .clusters()
      .map((c) => L.epoch(c.throttled_until))
      .filter((t) => t != null && t > now);
    clearTimeout(D.wake);
    if (ends.length) D.wake = setTimeout(draw, (Math.min(...ends) - now) * 1000 + 100);
  }

  function seen(rows) {
    const failed = rows.filter((j) => j.state_class === 'failed').map((j) => j.key);
    const known = load('seen', []);
    const fresh = failed.filter((key) => !known.includes(key));
    if (fresh.length) save('seen', [...known, ...fresh].slice(-SEEN));
  }

  async function reload(quiet) {
    try {
      await data.load({ reading: true });
      D.error = '';
    } catch (error) {
      D.error =
        error.status === 403
          ? "Cluster jobs are the owner's."
          : 'Cannot load the jobs: ' + error.message;
      if (quiet && data.get()) return;
    }
    draw();
  }

  async function explain() {
    try {
      D.meta = await sdk.api.get(`${API}/meta`);
      draw();
    } catch (error) {
      console.warn('no example for the settings', error);
    }
  }

  function draw() {
    if (!body.isConnected) return;
    const view = data.get();
    const keep = body.scrollTop;
    const focused = body.contains(document.activeElement)
      ? document.activeElement.closest('[data-key]')?.dataset.key
      : null;
    el.classList.toggle('compact', D.compact);
    controls.el.hidden = !view?.configured;
    const errors = (view?.errors || []).map((text) => h('div', { class: 'cj-warn', text }));
    clear(top, D.error && view ? h('div', { class: 'cj-warn', text: D.error }) : null, errors);
    if (!view) {
      clear(blocks, h('div', { class: 'empty', text: D.error || 'Loading…' }));
      return;
    }
    if (!view.configured) {
      clear(blocks, nothing(D));
      if (!D.meta) explain();
      return;
    }
    settle();
    controls.update();
    drawGroups(view);
    wake();
    body.scrollTop = keep;
    if (focused) blocks.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus();
  }

  function drawGroups(view) {
    const byCluster = D.f.g === 'cluster';
    const clusters = view.clusters || [];
    const by = Object.fromEntries(clusters.map((c) => [c.cluster, c]));
    const shown = D.f.cluster ? clusters.filter((c) => c.cluster === D.f.cluster) : clusters;
    const rows = D.rows();
    const groups = L.groupJobs(rows, D.f.g, shown);
    const all = view.jobs || [];
    const made = groups.map((g) => {
      const c = byCluster ? by[g.cluster] : null;
      const head = g.title || c ? clusterHead(D, g, c) : null;
      const section = h('section', { class: 'cj-group', 'data-testid': `jobs-group-${g.key}` });
      if (c && D.folded.has(g.key)) return clear(section, head);
      const done =
        c && D.f.state === 'active'
          ? all.filter((j) => j.cluster === g.key && j.state_class === 'done').length
          : 0;
      const list = !g.rows.length
        ? h('div', { class: 'muted cj-empty', text: 'no jobs match' })
        : D.compact
          ? cards(D, g, by)
          : table(D, g, by);
      const recent = done
        ? h('button', {
            class: 'cj-recent',
            type: 'button',
            onclick: () => D.setFilter({ cluster: g.key, state: 'all' }),
            text: `▸ recent (48 h): ${done} done`,
          })
        : null;
      return clear(section, head, list, recent);
    });
    const none = h('div', { class: 'empty', text: 'no jobs match' });
    clear(blocks, made.length ? made : none);
    seen(rows.flatMap((j) => (j.folded ? j.tasks : [j])));
  }

  const resize = new ResizeObserver(() => {
    const narrow =
      sdk.state.get().ui?.phone ||
      (header && window.matchMedia(NARROW_PAGE).matches) ||
      (el.clientWidth && el.clientWidth < NARROW_TILE_PX);
    if (Boolean(narrow) !== D.compact) {
      D.compact = Boolean(narrow);
      draw();
    }
  });
  resize.observe(el);
  D.compact = Boolean(sdk.state.get().ui?.phone);

  const stops = [
    data.subscribe(draw),
    sdk.events.on('x.cluster-jobs.changed', onChanged),
    () => resize.disconnect(),
  ];
  const reading = setInterval(() => reload(true), RELOAD_MS);
  draw();
  reload(false);

  return {
    update() {
      D.f = L.filterFromParams(io.read());
      draw();
    },
    focus() {
      body.querySelector('[data-key], input')?.focus();
    },
    destroy() {
      clearInterval(reading);
      clearTimeout(D.wake);
      for (const timer of D.timers) clearTimeout(timer);
      for (const stop of stops) stop();
    },
  };
}

function pageHead(D) {
  const { sdk } = D;
  return h(
    'header',
    { class: 'pane-head' },
    h(
      'button',
      {
        type: 'button',
        class: 'btn icon-btn topbar-back',
        'aria-label': 'Back',
        onclick: () => sdk.nav.back(),
      },
      sdk.ui.icon('back'),
    ),
    h('h1', {}, 'Jobs'),
    h('span', { class: 'cj-spacer' }),
    canAct(sdk)
      ? h(
          'button',
          {
            type: 'button',
            class: 'btn',
            'data-testid': 'jobs-refresh-all',
            'aria-label': 'Refresh all clusters',
            title: 'Poll every cluster now',
            onclick: (e) => D.refresh(null, e),
          },
          sdk.ui.icon('refresh'),
          h('span', { class: 'cj-wide', text: 'Refresh' }),
        )
      : null,
  );
}

/** What the page shows while no cluster is configured. */
function nothing(D) {
  const example = D.meta?.example || '';
  return h(
    'div',
    { class: 'cj-none', 'data-testid': 'jobs-none' },
    h('h2', { text: 'No cluster configured' }),
    h('p', { text: 'Nothing is polled yet. Add a cluster to config.toml, for example:' }),
    h('pre', { class: 'cj-example', tabindex: '0', text: example }),
    example
      ? h('button', {
          type: 'button',
          class: 'btn',
          text: 'Copy example',
          onclick: () => copy(D.sdk, example),
        })
      : null,
    h('p', {
      text:
        'ssh names an alias of your ~/.ssh/config that works without a prompt; ' +
        'host names a machine of your orberad inventory instead.',
    }),
    h('p', {
      text: 'These settings are read from config.toml only; restart the web server after a change.',
    }),
  );
}

/** The page: its filter lives in the URL query. */
export const pageView = (data) => (el, initial, api) => {
  const { sdk } = api;
  let route = initial.route;
  let view = null;
  const io = {
    read: () => route?.query || {},
    write: (f) => sdk.nav.go(L.pathFromFilter(f), { replace: true }),
  };
  view = createView(el, data, sdk, io, { header: true });
  return {
    update(state) {
      route = state.route || route;
      view.update();
    },
    focus: () => view.focus(),
    destroy: () => view.destroy(),
  };
};

/** A tile of a workspace: its filter is the panel's saved state. */
export const panelView = (data) => (el, initial, api) => {
  const { sdk } = api;
  let filter = initial?.filter || {};
  const io = {
    read: () => filter,
    write(f) {
      filter = L.paramsFromFilter(f);
      api.setState({ filter });
    },
  };
  const view = createView(el, data, sdk, io, { header: false });
  return {
    update(state) {
      if (state?.filter && JSON.stringify(state.filter) !== JSON.stringify(filter)) {
        filter = state.filter;
        view.update();
      }
    },
    focus: () => view.focus(),
    destroy: () => view.destroy(),
  };
};
