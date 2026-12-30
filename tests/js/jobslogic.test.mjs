import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from '../../src/orberad_cluster_jobs/static/jobslogic.js';

const NOW = Date.parse('2030-03-17T14:00:00Z') / 1000;
const job = (o = {}) => ({
  key: 'cluster1/1',
  id: '1',
  cluster: 'cluster1',
  name: 'x',
  state: 'RUNNING',
  state_class: 'running',
  account: 'acct-a',
  queue: 'part1',
  agent: null,
  tracked_by: null,
  array_parent: null,
  submit: '2030-03-17T13:00:00Z',
  ...o,
});
const agent = (key, via = 'registered', extra = {}) => ({
  ref: 'box1/' + key,
  via,
  level: 'certain',
  why: 'w',
  ...extra,
});

test('fmtDur: seconds, minutes, h:mm:ss, days', () => {
  assert.equal(L.fmtDur(null), '');
  assert.equal(L.fmtDur(45), '45s');
  assert.equal(L.fmtDur(125), '2:05');
  assert.equal(L.fmtDur(11560), '3:12:40');
  assert.equal(L.fmtDur(90000), '1d 1h');
  assert.equal(L.fmtDur(-5), '0s');
});

test('whenText: runtime, ETA with reason, no estimate, finished with exit code', () => {
  assert.equal(L.whenText(job({ elapsed_s: 11560 }), NOW), '3:12:40');
  const pending = { state_class: 'pending', state: 'PENDING', reason: 'Priority' };
  assert.match(
    L.whenText(job({ ...pending, eta: '2030-03-17T20:00:00Z' }), NOW),
    /^ETA .*\(Priority\)$/,
  );
  assert.equal(
    L.whenText(job({ ...pending, reason: 'Resources' }), NOW),
    'no estimate (Resources)',
  );
  const ended = { state_class: 'failed', state: 'FAILED', elapsed_s: 100, exit: '1:0' };
  assert.equal(L.whenText(job(ended), NOW), 'FAILED 1:40 exit 1:0');
  const done = { state_class: 'done', state: 'COMPLETED', elapsed_s: 100, exit: '0:0' };
  assert.equal(L.whenText(job(done), NOW), 'COMPLETED 1:40');
  assert.equal(
    L.whenText(job({ ...done, exit: '0:0', state: 'CANCELLED' }), NOW),
    'CANCELLED 1:40',
  );
});

test('leftText: a stale cluster whose time ran out is probably finished', () => {
  assert.equal(L.leftText(job({ left_s: 3600 }), { stale: false }, NOW), '1:00:00');
  assert.equal(L.leftText(job({ left_s: 0 }), { stale: true }, NOW), 'probably finished');
  const old = job({ left_s: 500, limit_s: 3600, start: '2030-03-17T12:00:00Z' });
  assert.equal(L.leftText(old, { stale: true }, NOW), 'probably finished');
  assert.equal(
    L.leftText(job({ state_class: 'pending', limit_s: 7200 }), {}, NOW),
    '2:00:00 limit',
  );
});

test('staleLabel: live, stale since with reason, never reached, snapshot, not collected', () => {
  const at = (s) => new Date((NOW - s) * 1000).toISOString();
  assert.match(L.staleLabel({ ok_ts: at(30) }, NOW), /^live /);
  assert.match(
    L.staleLabel({ stale: true, ok_ts: at(10800), error: 'ssh: timed out' }, NOW),
    /^STALE since .* - ssh: timed out$/,
  );
  assert.equal(L.staleLabel({ stale: true, ok_ts: null, error: 'x' }, NOW), 'never reached - x');
  assert.equal(L.staleLabel({ source: 'snapshot', ok_ts: at(7200) }, NOW), 'via snapshot, 2h old');
  assert.equal(L.staleLabel({ source: 'never', stale: false }, NOW), 'not collected');
});

test('viaGlyph: registered / stamped / bound are checks, inferred approximate, low a question', () => {
  assert.deepEqual(
    ['registered', 'stamped', 'bound'].map((v) => L.viaGlyph({ via: v })),
    ['✓', '✓', '✓'],
  );
  const inferred = (level) => L.viaGlyph({ via: 'inferred', level });
  assert.deepEqual(['high', 'medium', 'low'].map(inferred), ['≈', '≈', '?']);
  assert.equal(L.viaGlyph({ via: 'inferred-llm', level: 'low' }), '?');
  assert.equal(L.viaGlyph(null), '');
});

test('filter <-> query round trip; unknown values fall back', () => {
  const f = L.filterFromParams({
    cluster: 'cluster1',
    state: 'all',
    agent: 'box1/a1',
    g: 'none',
    bogus: 'x',
  });
  assert.deepEqual([f.cluster, f.state, f.agent, f.g], ['cluster1', 'all', 'box1/a1', 'none']);
  assert.equal(
    L.pathFromFilter(f),
    '/app/x/cluster-jobs?cluster=cluster1&agent=box1%2Fa1&state=all&g=none',
  );
  const params = Object.fromEntries(new URLSearchParams(L.paramsFromFilter(f)));
  assert.deepEqual(L.filterFromParams(params), f);
  assert.equal(L.pathFromFilter(L.filterFromParams({})), '/app/x/cluster-jobs');
  assert.equal(L.filterFromParams({ state: 'nonsense', g: 'x' }).state, 'active');
  assert.equal(L.filterFromParams({ g: 'x' }).g, 'cluster');
  assert.equal(L.chipPath('box1/a1'), '/app/x/cluster-jobs?agent=box1%2Fa1&state=all&g=none');
});

test('matches: state classes, recent failures under active, cluster, agent, search', () => {
  const f = (o) => ({ ...L.filterFromParams({}), ...o });
  assert.ok(L.matches(job(), f({}), NOW));
  assert.ok(!L.matches(job({ state_class: 'done' }), f({}), NOW));
  const failed = (hours) =>
    job({ state_class: 'failed', end: new Date((NOW - hours * 3600) * 1000).toISOString() });
  assert.ok(L.matches(failed(47), f({}), NOW));
  assert.ok(!L.matches(failed(49), f({}), NOW));
  assert.ok(L.matches(job({ state_class: 'done' }), f({ state: 'all' }), NOW));
  assert.ok(!L.matches(job(), f({ state: 'failed' }), NOW));
  assert.ok(!L.matches(job(), f({ cluster: 'cluster2' }), NOW));
  assert.ok(L.matches(job(), f({ agent: 'none' }), NOW));
  const owned = job({ agent: agent('a1') });
  assert.ok(!L.matches(owned, f({ agent: 'none' }), NOW));
  assert.ok(L.matches(owned, f({ agent: 'box1/a1' }), NOW));
  assert.ok(L.matches(owned, f({ agent: 'a1' }), NOW));
  assert.ok(!L.matches(owned, f({ agent: 'b2' }), NOW));
  assert.ok(L.matches({ ...owned, tracked_by: 'box1/b2' }, f({ agent: 'b2' }), NOW));
  assert.ok(L.matches(job({ name: 'demo_IC_v2' }), f({ q: 'ic_V' }), NOW));
  assert.ok(L.matches(job({ workdir: '/scratch/alice/y' }), f({ q: 'scratch/alice' }), NOW));
  assert.ok(!L.matches(job(), f({ q: 'zzz' }), NOW));
  assert.ok(L.matches(job({ id: '5_3' }), f({ id: '5' }), NOW));
  assert.ok(!L.matches(job({ id: '55' }), f({ id: '5' }), NOW));
});

test('sortJobs: state rank then ETA, a click flips, shift adds a second key', () => {
  const rows = [
    job({ id: '3', state_class: 'pending', eta: '2030-03-18T00:00:00Z' }),
    job({ id: '1', state_class: 'failed' }),
    job({ id: '2', elapsed_s: 100 }),
    job({ id: '4', elapsed_s: 900 }),
    job({ id: '5', state_class: 'pending', eta: '2030-03-17T20:00:00Z' }),
  ];
  // running (longest first), pending by ETA, failed
  assert.deepEqual(
    L.sortJobs(rows).map((j) => j.id),
    ['4', '2', '5', '3', '1'],
  );
  assert.deepEqual(
    L.sortJobs(rows, [['id', -1]]).map((j) => j.id),
    ['5', '4', '3', '2', '1'],
  );
  assert.deepEqual(L.nextSort(L.DEFAULT_SORT, 'id', false), [['id', 1]]);
  assert.deepEqual(L.nextSort([['id', 1]], 'id', false), [['id', -1]]);
  assert.deepEqual(L.nextSort([['state', 1]], 'name', true), [
    ['state', 1],
    ['name', 1],
  ]);
  const two = [
    ['state', 1],
    ['name', 1],
  ];
  assert.deepEqual(L.nextSort(two, 'name', true), [
    ['state', 1],
    ['name', -1],
  ]);
});

const task = (n, cls, extra = {}) =>
  job({
    id: '9_' + n,
    key: 'cluster1/9_' + n,
    state_class: cls,
    state: cls.toUpperCase(),
    array_parent: '9',
    array_task: String(n),
    cpus: 10,
    elapsed_s: n * 10,
    left_s: 100 - n,
    ...extra,
  });

test('foldArrays: tasks fold under their parent with a count line; others pass through', () => {
  const rest = task(0, 'pending', { id: '9_[5-9]', array_task: '[5-9%2]', array_n: 5 });
  const rows = L.foldArrays([job(), task(3, 'running'), task(4, 'running'), rest]);
  assert.equal(rows.length, 2);
  const p = rows[1];
  assert.ok(p.folded && p.tasks.length === 3 && p.state_class === 'running');
  assert.equal(p.id, '9_[3-9]');
  assert.equal(p.summary, '7 tasks: 2 running, 5 pending');
  assert.equal(p.left_s, 96);
  assert.equal(p.cpus, 20);
});

test('foldArrays: a PBS array row counts only the subjobs that have no row', () => {
  const pbs = (id, cls, extra) => job({ id, array_parent: '7', state_class: cls, ...extra });
  const rows = L.foldArrays([
    pbs('7[]', 'running', { array_task: '[1-4]', array_n: 4 }),
    pbs('7[1]', 'running', { array_task: '[1]' }),
    pbs('7[2]', 'done', { array_task: '[2]' }),
  ]);
  assert.equal(rows[0].id, '7[1-4]');
  assert.equal(rows[0].summary, '4 tasks: 3 running, 0 pending, 1 done');
});

test('groupJobs: every cluster shows, agents and projects by name, none is one block', () => {
  const rows = [
    job({ cluster: 'cluster3', id: '2' }),
    job({ agent: agent('b2'), project: 'demo-project' }),
  ];
  const cl = [{ cluster: 'cluster1' }, { cluster: 'cluster2' }, { cluster: 'cluster3' }];
  assert.deepEqual(
    L.groupJobs(rows, 'cluster', cl).map((g) => [g.key, g.rows.length]),
    [
      ['cluster1', 1],
      ['cluster2', 0],
      ['cluster3', 1],
    ],
  );
  assert.deepEqual(
    L.groupJobs(rows, 'agent', cl).map((g) => g.title),
    ['box1/b2', 'no agent'],
  );
  assert.deepEqual(
    L.groupJobs(rows, 'project', cl).map((g) => g.title),
    ['demo-project', 'no project'],
  );
  assert.equal(L.groupJobs(rows, 'none', cl).length, 1);
});

test('facets and counts', () => {
  const rows = [
    job({ account: 'acct-b', project: 'demo-project', agent: agent('s1') }),
    job({
      id: '2',
      key: 'cluster1/2',
      account: 'acct-a',
      state_class: 'failed',
      agent: agent('s1'),
    }),
    job({ id: '3' }),
  ];
  const f = L.facets(rows);
  assert.deepEqual(f.account, [
    ['acct-a', 2],
    ['acct-b', 1],
  ]);
  assert.deepEqual(f.queue, [['part1', 3]]);
  assert.deepEqual(f.project, [['demo-project', 1]]);
  assert.deepEqual(f.agent, [['box1/s1', 2]]);
  assert.equal(f.unattributed, 1);
  assert.deepEqual(L.counts(rows), { running: 2, pending: 0, failed: 1 });
  assert.equal(L.badgeCount(rows, []), 3);
  assert.equal(L.badgeCount(rows, ['cluster1/2']), 2);
});

test('countsByAgent: submitter and tracker, failures of a day, each array task once', () => {
  const end = new Date((NOW - 3600) * 1000).toISOString();
  const found = L.countsByAgent(
    [
      job({ agent: agent('s1'), tracked_by: 'box1/s2' }),
      job({ id: '2', state_class: 'failed', end, agent: agent('s1'), tracked_by: 'box1/s1' }),
      job({ id: '3', state_class: 'failed', end: '2030-03-01T00:00:00Z', agent: agent('s1') }),
      task(1, 'pending', { agent: agent('s3'), array_task: '[1-20]', array_n: 20 }),
    ],
    NOW,
  );
  assert.deepEqual(found['box1/s1'], {
    running: 1,
    pending: 0,
    failed24: 1,
    clusters: ['cluster1'],
  });
  assert.equal(found['box1/s2'].running, 1);
  assert.equal(found['box1/s3'].pending, 20);
});

test('chip and badge text: both counts; failures alone only when nothing is active', () => {
  assert.deepEqual(L.chipText({ running: 1, pending: 1, failed24: 0 }), {
    text: '⏳ 2 jobs',
    cls: 'run',
  });
  assert.deepEqual(L.chipText({ running: 2, pending: 1, failed24: 1 }), {
    text: '⏳ 3 jobs · 1 failed',
    cls: 'bad',
  });
  assert.deepEqual(L.chipText({ running: 0, pending: 0, failed24: 1 }), {
    text: '✗ 1 failed',
    cls: 'bad',
  });
  assert.equal(L.chipText({ running: 0, pending: 0, failed24: 0 }), null);
  assert.equal(L.chipText(undefined), null);
  assert.equal(L.badgeText({ running: 3, pending: 0, failed24: 0 }).text, '⏳3');
  assert.equal(L.badgeText({ running: 3, pending: 0, failed24: 1 }).text, '⏳3 ✗1');
  assert.equal(L.badgeText({ running: 0, pending: 0, failed24: 2 }).text, '✗2');
  assert.equal(L.badgeText(undefined), null);
});

test('memoryText: a peak and a request in the same unit', () => {
  assert.equal(L.memoryText('2048000K', '64G'), '2.0G of 64G');
  assert.equal(L.memoryText('4096mb', '8gb'), '4G of 8G');
  assert.equal(L.memoryText('900K', '4000Mc'), '0.9M of 4000M');
  assert.equal(L.memoryText(null, '64G'), '? of 64G');
  assert.equal(L.memoryText('512M', null), '0.5G of ?');
  assert.equal(L.memoryText('odd', '1G'), 'odd of 1G');
});

test('refKey and refToken: brackets go as the parent id; other characters are quoted', () => {
  assert.equal(L.refKey(job()), 'cluster1/1');
  assert.equal(L.refKey(task(3, 'running')), 'cluster1/9_3');
  assert.equal(L.refKey(task(1, 'pending', { id: '9_[1-20]' })), 'cluster1/9');
  assert.equal(L.refToken('cluster1/1001'), '@job:cluster1/1001');
  assert.equal(L.refToken('cluster1/2001_[1-20]'), '@job:"cluster1/2001_[1-20]"');
});

test('the size of a card is short', () => {
  assert.equal(L.sizeShort({ nodes: 1, cpus: 32 }), '1n/32c');
  assert.equal(L.sizeShort({ nodes: 1, cpus: 8, gpus: 1 }), '1n/8c/1g');
  assert.equal(L.sizeShort({ cpus: 4 }), '-n/4c');
  assert.equal(L.sizeShort({}), '');
});
