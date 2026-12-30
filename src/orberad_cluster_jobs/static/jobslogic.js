// Cluster jobs, the pure part: filters, sort keys, grouping, array folding, duration / ETA /
// freshness text, the URL query <-> filter mapping. No DOM, no fetch: node tests import it.
// Times are epoch seconds (`now`), job times ISO strings.

import { ACTIVE, PATH, epoch, weights } from './jobsagents.js';

export * from './jobsagents.js';
export const CLASSES = ['running', 'pending', 'failed', 'done', 'cancelled', 'other'];
export const STATES = ['active', 'running', 'pending', 'failed', 'done', 'all'];
export const COLUMNS = [
  ['id', 'ID'],
  ['state', 'State'],
  ['name', 'Name'],
  ['res', 'Nodes / CPUs'],
  ['part', 'Queue'],
  ['account', 'Account'],
  ['qos', 'QOS'],
  ['mem', 'Memory'],
  ['when', 'Runtime / ETA'],
  ['left', 'Left'],
  ['submit', 'Submitted'],
  ['agent', 'Agent'],
  ['project', 'Project'],
];
export const DEFAULT_COLS = [
  'id',
  'state',
  'name',
  'res',
  'part',
  'account',
  'when',
  'left',
  'agent',
];
export const GROUPS = ['cluster', 'agent', 'project', 'none'];

/** `3:12:40`, `24:00`, `45s`: seconds as a short duration. */
export function fmtDur(s) {
  if (s == null || !Number.isFinite(s)) return '';
  s = Math.max(0, Math.round(s));
  const d = Math.floor(s / 86400);
  const hh = Math.floor((s % 86400) / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  if (d) return `${d}d ${hh}h`;
  if (hh) return `${hh}:${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
  if (mm) return `${mm}:${String(ss).padStart(2, '0')}`;
  return `${ss}s`;
}

/** Local clock text of an ISO time: `04:10` today, `Dec 13 04:10` otherwise. */
export function clockOf(iso, now) {
  const t = epoch(iso);
  if (t == null) return '';
  const d = new Date(t * 1000);
  const n = new Date(now * 1000);
  const pad = (x) => String(x).padStart(2, '0');
  const same =
    d.getFullYear() === n.getFullYear() &&
    d.getMonth() === n.getMonth() &&
    d.getDate() === n.getDate();
  const day = same ? '' : d.toLocaleString('en', { month: 'short', day: 'numeric' }) + ' ';
  return day + pad(d.getHours()) + ':' + pad(d.getMinutes());
}

/** The runtime / ETA cell: `3:12:40` running, `ETA 04:10 (Priority)` or `no estimate (Priority)`
 * pending, `FAILED 3:12:40 exit 1:0` finished (the exit code only when it is not zero). */
export function whenText(j, now) {
  if (j.state_class === 'running') return fmtDur(j.elapsed_s);
  if (j.state_class === 'pending') {
    const eta = j.eta ? 'ETA ' + clockOf(j.eta, now) : 'no estimate';
    return eta + (j.reason ? ` (${j.reason})` : '');
  }
  const exit = j.exit != null ? String(j.exit) : '';
  const code = exit.replace(/[:0]/g, '') !== '' ? ' exit ' + exit : '';
  return (j.state || '') + (j.elapsed_s != null ? ' ' + fmtDur(j.elapsed_s) : '') + code;
}

const UNITS = 'KMGTP';
const SIZE = /^([0-9]+(?:\.[0-9]+)?)\s*([KMGTP]?)(?:i?B)?[cn]?$/i;
/** Bytes of a scheduler size: `2048000K`, `64G`, `4096mb`, `4000Mc` (per core), a bare number. */
export function sizeBytes(text) {
  const found = SIZE.exec(String(text ?? '').trim());
  if (!found) return null;
  const unit = found[2].toUpperCase();
  return Number(found[1]) * 1024 ** (unit ? UNITS.indexOf(unit) + 1 : 0);
}
/** `2.0G of 64G`: a peak and a request in the request's unit (else the peak's own). */
export function memoryText(peak, asked) {
  const [used, want] = [sizeBytes(peak), sizeBytes(asked)];
  const unit = /([KMGTP])/i.exec(String(asked ?? ''))?.[1]?.toUpperCase() || 'G';
  const scale = 1024 ** (UNITS.indexOf(unit) + 1);
  const shown = (bytes, raw) => {
    if (bytes == null) return raw ?? '?';
    const n = bytes / scale;
    return (n >= 100 || Number.isInteger(n) ? Math.round(n) : n.toFixed(1)) + unit;
  };
  return `${shown(used, peak)} of ${shown(want, asked)}`;
}

/** Time left of a running job; a stale cluster's job whose cached time ran out is
 * "probably finished". */
export function leftText(j, c, now) {
  if (j.state_class !== 'running') {
    return j.state_class === 'pending' && j.limit_s ? fmtDur(j.limit_s) + ' limit' : '';
  }
  if (c && c.stale) {
    // the cached time left does not move while the cluster is not heard of
    const start = epoch(j.start);
    const over = start != null && j.limit_s ? now >= start + j.limit_s : false;
    if (over || (j.left_s != null && j.left_s <= 0)) return 'probably finished';
  }
  return j.left_s != null ? fmtDur(j.left_s) : '';
}

/** Freshness line of a cluster header. */
export function staleLabel(c, now) {
  if (c.source === 'snapshot') {
    const age = c.snapshot_age_s ?? now - (epoch(c.ok_ts) ?? now);
    return `via snapshot, ${ageText(age)} old`;
  }
  if (c.stale && !c.ok_ts) return 'never reached' + (c.error ? ' - ' + c.error : '');
  if (c.stale) return `STALE since ${clockOf(c.ok_ts, now)}` + (c.error ? ' - ' + c.error : '');
  if (!c.ok_ts) return 'not collected';
  return 'live ' + clockOf(c.ok_ts, now);
}
export function ageText(s) {
  s = Math.max(0, s);
  if (s >= 86400) return Math.floor(s / 86400) + 'd';
  if (s >= 3600) return Math.floor(s / 3600) + 'h';
  return Math.max(1, Math.floor(s / 60)) + 'm';
}

/** ✓ registered / stamped / bound, ≈ inferred high or medium, ? inferred low or by a model,
 * '' none. */
export function viaGlyph(a) {
  if (!a) return '';
  const via = String(a.via || '');
  if (via === 'inferred-llm' || (via === 'inferred' && a.level === 'low')) return '?';
  return via === 'inferred' ? '≈' : '✓';
}

const gpuText = (j) => (j.gpus ? `/${j.gpus}g` : '');
export const resText = (j) =>
  j.nodes != null || j.cpus != null ? `${j.nodes ?? '-'} / ${j.cpus ?? '-'}${gpuText(j)}` : '';
/** The size on a card, as the old page wrote it: `1n/32c`, `1n/8c/1g`. */
export const sizeShort = (j) =>
  j.nodes != null || j.cpus != null ? `${j.nodes ?? '-'}n/${j.cpus ?? '-'}c${gpuText(j)}` : '';

/** URL query -> filter. Unknown keys are ignored; `state` must be one of STATES; `g` one of
 * GROUPS. */
export function filterFromParams(p) {
  p = p || {};
  return {
    cluster: p.cluster || '',
    state: STATES.includes(p.state) ? p.state : 'active',
    account: p.account || '',
    queue: p.queue || '',
    agent: p.agent || '',
    project: p.project || '',
    q: p.q || '',
    id: p.id || '',
    g: GROUPS.includes(p.g) ? p.g : 'cluster',
  };
}
export function paramsFromFilter(f) {
  const out = {};
  for (const k of ['cluster', 'account', 'queue', 'agent', 'project', 'q', 'id']) {
    if (f[k]) out[k] = f[k];
  }
  if (f.state && f.state !== 'active') out.state = f.state;
  if (f.g && f.g !== 'cluster') out.g = f.g;
  return out;
}
export function pathFromFilter(f) {
  const q = new URLSearchParams(paramsFromFilter(f)).toString();
  return PATH + (q ? '?' + q : '');
}

/** The part of an agent ref `<host>/<key>` after the machine. */
export const shortRef = (ref) => String(ref || '').slice(String(ref || '').indexOf('/') + 1);
const isAgent = (ref, wanted) => Boolean(ref) && (ref === wanted || shortRef(ref) === wanted);

/** Does a job pass the filter? `now` only for "failures of the last 48 h" under `active`. */
export function matches(j, f, now) {
  const cls = j.state_class;
  if (f.state === 'active') {
    const recent = cls === 'failed' && now - (epoch(j.end || j.submit) || 0) < 48 * 3600;
    if (!ACTIVE.includes(cls) && !recent) return false;
  } else if (f.state !== 'all' && cls !== f.state) return false;
  if (f.cluster && j.cluster !== f.cluster) return false;
  if (f.account && j.account !== f.account) return false;
  if (f.queue && j.queue !== f.queue) return false;
  if (f.project && j.project !== f.project) return false;
  if (f.id && j.id !== f.id && !['_', '['].some((c) => String(j.id).startsWith(f.id + c))) {
    return false;
  }
  if (f.agent === 'none') {
    if (j.agent) return false;
  } else if (f.agent) {
    if (!isAgent(j.agent?.ref, f.agent) && !isAgent(j.tracked_by, f.agent)) return false;
  }
  if (f.q) {
    const q = f.q.toLowerCase();
    const where = [j.id, j.name, j.workdir, j.local_workdir, j.note, j.project];
    if (
      !where.some((x) =>
        String(x || '')
          .toLowerCase()
          .includes(q),
      )
    )
      return false;
  }
  return true;
}

const RANK = { running: 0, pending: 1, failed: 2, done: 3, cancelled: 4, other: 5 };
const KEYS = {
  state: (j) => RANK[j.state_class] ?? 9,
  id: (j) => parseInt(j.id, 10) || 0,
  name: (j) => (j.name || '').toLowerCase(),
  part: (j) => j.queue || '',
  account: (j) => j.account || '',
  res: (j) => j.cpus || 0,
  when: (j) => (j.state_class === 'running' ? -(j.elapsed_s || 0) : (epoch(j.eta) ?? 9e12)),
  left: (j) => j.left_s ?? 9e12,
  submit: (j) => epoch(j.submit) || 0,
  agent: (j) => (j.agent && j.agent.ref) || '~',
  project: (j) => j.project || '~',
  qos: (j) => j.qos || '',
  mem: (j) => j.mem || '',
};
export const DEFAULT_SORT = [
  ['state', 1],
  ['when', 1],
];

/** Sort by one or two keys ([[key, dir]]); stable. */
export function sortJobs(rows, keys = DEFAULT_SORT) {
  const ks = keys.filter(([k]) => KEYS[k]);
  const idx = new Map(rows.map((r, i) => [r, i]));
  return [...rows].sort((a, b) => {
    for (const [k, d] of ks) {
      const x = KEYS[k](a);
      const y = KEYS[k](b);
      if (x < y) return -d;
      if (x > y) return d;
    }
    return idx.get(a) - idx.get(b);
  });
}
/** Click = that key alone; shift-click = it becomes the second key; clicking the first key again
 * flips it. */
export function nextSort(keys, key, shift) {
  const first = keys[0];
  if (shift && first && first[0] !== key) {
    const cur = keys[1] && keys[1][0] === key ? keys[1][1] : 0;
    return [first, [key, cur ? -cur : 1]];
  }
  return [[key, first && first[0] === key ? -first[1] : 1]];
}

/** `2001_[1-20]`: the id of a folded array, from the task numbers of its rows. */
function arrayId(tasks, parent) {
  const found = [];
  for (const t of tasks) {
    const spec = String(t.array_task ?? '').replace(/[%:]\d+/g, '');
    for (const n of spec.match(/\d+/g) || []) found.push(Number(n));
  }
  if (!found.length) return parent;
  const low = Math.min(...found);
  const high = Math.max(...found);
  const range = low === high ? `[${low}]` : `[${low}-${high}]`;
  return parent + (tasks.some((t) => String(t.id).includes('_')) ? '_' : '') + range;
}

function summarise(p) {
  const weighed = weights(p.tasks, p.array_parent);
  const of = (cls) => p.tasks.reduce((s, t) => s + (t.state_class === cls ? weighed.get(t) : 0), 0);
  const n = [...weighed.values()].reduce((s, w) => s + w, 0);
  const run = of('running');
  const pend = of('pending');
  const rest = ['done', 'failed', 'cancelled']
    .map((cls) => [of(cls), cls])
    .filter(([count]) => count)
    .map(([count, cls]) => `, ${count} ${cls}`);
  p.summary = `${n} tasks: ${run} running, ${pend} pending${rest.join('')}`;
  const shown = sortJobs(p.tasks, [['state', 1]])[0];
  p.state_class = run ? 'running' : pend ? 'pending' : shown.state_class;
  p.state = run ? 'RUNNING' : pend ? 'PENDING' : shown.state;
}

/** Array tasks fold under their parent: a row {folded, tasks: [...]} stands for the parent id;
 * other jobs pass through. */
export function foldArrays(rows) {
  const parents = new Map();
  const out = [];
  for (const j of rows) {
    if (!j.array_parent) {
      out.push(j);
      continue;
    }
    const key = j.cluster + '/' + j.array_parent;
    let p = parents.get(key);
    if (!p) {
      p = { ...j, key: 'array:' + key, folded: true, tasks: [] };
      parents.set(key, p);
      out.push(p);
    }
    p.tasks.push(j);
  }
  for (const p of parents.values()) {
    p.id = arrayId(p.tasks, p.array_parent);
    summarise(p);
    const running = p.tasks.filter((t) => t.state_class === 'running');
    p.cpus = running.reduce((s, t) => s + (t.cpus || 0), 0) || p.cpus;
    p.elapsed_s = Math.max(...p.tasks.map((t) => t.elapsed_s || 0));
    const lefts = running.filter((t) => t.left_s != null).map((t) => t.left_s);
    p.left_s = lefts.length ? Math.min(...lefts) : null;
    p.eta =
      p.tasks
        .map((t) => t.eta)
        .filter(Boolean)
        .sort()[0] || null;
    const attributed = p.tasks.find((t) => t.agent) || {};
    p.agent = attributed.agent || null;
    p.tracked_by = attributed.tracked_by || null;
  }
  return out;
}

/** Group rows: [{key, title, cluster, rows}] in the cluster order of `clusters`, agents by ref,
 * projects by name. */
export function groupJobs(rows, by, clusters = []) {
  if (by === 'none') return [{ key: 'all', title: '', rows }];
  const map = new Map();
  const keyOf = (j) =>
    by === 'agent'
      ? j.agent
        ? j.agent.ref
        : '-'
      : by === 'project'
        ? j.project || '-'
        : j.cluster;
  for (const j of rows) {
    const k = keyOf(j);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(j);
  }
  if (by === 'cluster') {
    // every known cluster shows, even without a row: its freshness line is the information
    for (const c of clusters) if (!map.has(c.cluster)) map.set(c.cluster, []);
    const order = clusters.map((c) => c.cluster);
    return [...map.entries()]
      .sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]))
      .map(([k, r]) => ({ key: k, title: k, cluster: k, rows: r }));
  }
  const none = by === 'agent' ? 'no agent' : 'no project';
  return [...map.entries()]
    .sort((a, b) => (a[0] === '-') - (b[0] === '-') || a[0].localeCompare(b[0]))
    .map(([k, r]) => ({ key: k, title: k === '-' ? none : k, rows: r }));
}

/** Distinct values for the filter menus, each with its number of jobs: {cluster: [[value, n]]}. */
export function facets(jobs) {
  const counted = (of) => {
    const found = new Map();
    for (const value of jobs.map(of)) if (value) found.set(value, (found.get(value) || 0) + 1);
    return [...found].sort((a, b) => a[0].localeCompare(b[0]));
  };
  return {
    cluster: counted((j) => j.cluster),
    account: counted((j) => j.account),
    queue: counted((j) => j.queue),
    agent: counted((j) => j.agent?.ref),
    project: counted((j) => j.project),
    unattributed: jobs.filter((j) => !j.agent).length,
  };
}

/** The sidebar / More badge: running + failed since the last look (`seenKeys` = the failures
 * already seen). */
export function badgeCount(jobs, seenKeys) {
  const seen = new Set(seenKeys || []);
  return jobs.filter(
    (j) => j.state_class === 'running' || (j.state_class === 'failed' && !seen.has(j.key)),
  ).length;
}

/** Counts of a list of rows. */
export function counts(rows) {
  const c = { running: 0, pending: 0, failed: 0 };
  for (const j of rows) if (j.state_class in c) c[j.state_class]++;
  return c;
}

/** A cluster's colour, only when it is one that can be a CSS value. */
export const safeColour = (text) => (/^#[0-9a-fA-F]{6}$/.test(text || '') ? text : null);
