// The detail of one job, at the right side of a wide screen and the whole height of a phone.

import { agentName, canAct, clear, copy, h } from './dom.js';
import * as L from './jobslogic.js';
import { agentChip, stateDot, stateWord } from './table.js';

const percent = (n) => (n == null ? '?' : `${Math.round(n)}%`);

function efficiency(e) {
  if (!e) return null;
  const memory = L.memoryText(e.mem_peak, e.mem_req);
  const time = [e.elapsed_s, e.limit_s].map((v) => (v == null ? '?' : L.fmtDur(v))).join(' of ');
  return `CPU ${percent(e.cpu_pct)} · memory peak ${memory} · time ${time}`;
}

function fields(D, j) {
  const now = D.data.now();
  const at = (iso) => L.clockOf(iso, now);
  const array = j.array_parent ? `${j.array_parent} ${j.array_task || ''}`.trim() : null;
  const runtime = [L.fmtDur(j.elapsed_s), j.limit_s ? `${L.fmtDur(j.limit_s)} limit` : ''];
  const res = `${j.nodes ?? '-'} / ${j.cpus ?? '-'} / ${j.gpus || 0}`;
  return [
    ['Name', j.name],
    ['Queue', j.queue],
    ['Account', j.account],
    ['QOS', j.qos],
    ['Nodes / CPUs / GPUs', res],
    ['Memory', j.mem],
    ['Submitted', at(j.submit)],
    ['Started', at(j.start)],
    ['ETA', at(j.eta)],
    ['Ended', at(j.end)],
    ['Runtime / limit', runtime.filter(Boolean).join(' / ')],
    ['Exit code', j.exit],
    ['Dependency', j.dependency],
    ['Array', array],
    ['Nodes', j.nodelist],
    ['Host', j.host],
    ['Process', j.pid],
    ['Command', j.cmd],
    ['Comment', j.comment],
    ['Token', j.token],
    ['Workdir (cluster)', j.workdir, true],
    ['Workdir (here)', j.local_workdir, true],
    ['stdout', j.stdout, true],
    ['stderr', j.stderr, true],
    ['Efficiency', efficiency(j.efficiency)],
    ['Project', j.project],
    ['Note', j.note],
    ['Data', j.source && j.source !== 'live' && j.source !== 'process' ? j.source : null],
    ['Unparsed', j.raw],
  ];
}

function row(D, [name, value, copied]) {
  if (value == null || value === '') return null;
  return h(
    'div',
    { class: 'cj-drow' },
    h('span', { class: 'muted', text: name }),
    h('span', { class: 'cj-dval', text: String(value) }),
    copied
      ? h(
          'button',
          {
            class: 'btn icon-btn',
            type: 'button',
            'aria-label': `Copy ${name}`,
            onclick: () => copy(D.sdk, String(value)),
          },
          D.sdk.ui.icon('copy'),
        )
      : null,
  );
}

function agentRow(D, j) {
  const a = j.agent;
  const why = a
    ? h(
        'span',
        {},
        agentChip(D, j),
        h('div', { class: 'muted cj-small', 'data-testid': 'job-why' }, `${a.via}: ${a.why}`),
      )
    : h(
        'span',
        { class: 'muted', 'data-testid': 'job-why' },
        'none: no registration or stamp',
        j.candidates?.length
          ? `; could be ${j.candidates.map((ref) => agentName(D.sdk, ref)).join(', ')}`
          : '',
      );
  const also = (j.also || []).map((ref) => agentName(D.sdk, ref)).join(', ');
  return [
    h('div', { class: 'cj-drow' }, h('span', { class: 'muted', text: 'Agent' }), why),
    also ? row(D, ['Also registered by', also]) : null,
  ];
}

function actions(D, j, close) {
  const ref = j.agent?.ref;
  const button = (text, run) => h('button', { class: 'btn', type: 'button', text, onclick: run });
  const go = (path) => {
    close();
    D.sdk.nav.go(path);
  };
  return h(
    'div',
    { class: 'cj-actions' },
    ref ? button('Open agent chat', () => go(D.sdk.nav.agent(ref))) : null,
    ref
      ? button('Jobs of this agent', () => {
          close();
          D.setFilter({ agent: ref, state: 'all', cluster: '' });
        })
      : null,
    button('Copy reference', () => copy(D.sdk, L.refToken(L.refKey(j)))),
  );
}

export function openDetail(D, j0) {
  const box = h('div', { class: 'cj-detail', 'data-testid': 'jobs-detail' });
  let sheet = null;
  const fill = (j, note) =>
    clear(
      box,
      h(
        'div',
        { class: 'cj-dhead' },
        stateDot(j),
        stateWord(j),
        j.reason ? h('span', { class: 'muted', text: `(${j.reason})` }) : null,
      ),
      fields(D, j).map((found) => row(D, found)),
      agentRow(D, j),
      actions(D, j, () => sheet.close()),
      note ? h('div', { class: 'muted cj-small', text: note }) : null,
    );
  fill(j0);
  sheet = D.sdk.ui.sheet(`${j0.cluster} ${j0.id}`, box);
  sheet.el.classList.add('cj-side');
  // only the owner may ask for what a job's own query adds
  if (!canAct(D.sdk)) return;
  D.data
    .job(j0.key)
    .then((full) => {
      if (full && box.isConnected) fill({ ...j0, ...full });
    })
    .catch((error) => {
      if (box.isConnected) fill(j0, 'Details unavailable: ' + error.message);
    });
}
