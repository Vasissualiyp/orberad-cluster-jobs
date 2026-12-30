// What agents have of the jobs: the counts per agent, the chip and badge texts and the reference
// a job is carried by. Pure; `jobslogic.js` hands all of it on.

export const PATH = '/app/x/cluster-jobs';
export const ACTIVE = ['pending', 'running'];

export const epoch = (iso) => {
  const t = Date.parse(iso || '');
  return Number.isFinite(t) ? t / 1000 : null;
};

/** How many tasks each row of one array stands for, each task once: the row of a PBS array stands
 * only for the subjobs that have no row of their own. */
export function weights(tasks, parent) {
  const whole = (t) => t.id === `${parent}[]`;
  const listed = tasks.reduce((s, t) => s + (whole(t) ? 0 : t.array_n || 1), 0);
  return new Map(
    tasks.map((t) => [t, whole(t) ? Math.max(0, (t.array_n || 1) - listed) : t.array_n || 1]),
  );
}

/** What each agent has, for its submitter and its tracker: {ref: {running, pending, failed24,
 * clusters}}, as the service's `counts()` says it. */
export function countsByAgent(jobs, now) {
  const out = {};
  const arrays = new Map();
  for (const j of jobs) {
    if (!j.array_parent) continue;
    const key = j.cluster + '/' + j.array_parent;
    if (!arrays.has(key)) arrays.set(key, []);
    arrays.get(key).push(j);
  }
  const weighed = new Map();
  for (const tasks of arrays.values()) {
    for (const [job, w] of weights(tasks, tasks[0].array_parent)) weighed.set(job, w);
  }
  for (const j of jobs) {
    const cls = j.state_class;
    const end = epoch(j.end);
    const lately = cls === 'failed' && end != null && now - end < 86400;
    if (!ACTIVE.includes(cls) && !lately) continue;
    const field = lately ? 'failed24' : cls;
    for (const ref of new Set([j.agent?.ref, j.tracked_by].filter(Boolean))) {
      out[ref] ??= { running: 0, pending: 0, failed24: 0, clusters: [] };
      out[ref][field] += weighed.get(j) ?? (j.array_n || 1);
      if (!lately && !out[ref].clusters.includes(j.cluster)) out[ref].clusters.push(j.cluster);
    }
  }
  return out;
}

/** The chip in a chat header: `⏳ 3 jobs · 1 failed`; the failures of the last 24 h alone only
 * when nothing is active. */
export function chipText(n) {
  if (!n) return null;
  const active = (n.running || 0) + (n.pending || 0);
  const bad = n.failed24 || 0;
  if (bad && !active) return { text: `✗ ${bad} failed`, cls: 'bad' };
  if (!active) return null;
  const text = `⏳ ${active} job${active > 1 ? 's' : ''}` + (bad ? ` · ${bad} failed` : '');
  return { text, cls: bad ? 'bad' : 'run' };
}
/** The same on a card, short: `⏳3`, `⏳3 ✗1`, `✗1`. */
export function badgeText(n) {
  const full = chipText(n);
  if (!full) return null;
  const active = (n.running || 0) + (n.pending || 0);
  const parts = [active ? `⏳${active}` : '', n.failed24 ? `✗${n.failed24}` : ''];
  return { text: parts.filter(Boolean).join(' '), cls: full.cls, label: full.text };
}
export const chipPath = (ref) =>
  PATH + '?' + new URLSearchParams({ agent: ref, state: 'all', g: 'none' }).toString();

/** The key a reference carries: an array, and any of its rows with brackets, as the parent id. */
export function refKey(j) {
  if (j.array_parent && (j.folded || /[[\]]/.test(j.id))) return `${j.cluster}/${j.array_parent}`;
  return `${j.cluster}/${j.id}`;
}
/** `@job:cluster1/1001`, quoted when the key has other characters than a plain one. */
export function refToken(key) {
  return /^[A-Za-z0-9._/-]+$/.test(key) ? `@job:${key}` : `@job:"${key}"`;
}
