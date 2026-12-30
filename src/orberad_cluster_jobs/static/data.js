// The browser service `cluster-jobs.data`: the last view of the jobs, kept fresh by the server's
// events, and what each agent has of it.

import { countsByAgent, epoch } from './jobslogic.js';

const API = '/api/x/cluster-jobs';
const NOT_YET_MS = [1500, 4000, 10000]; // a first view may come before the first poll is over

const sameCounts = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function createData(sdk) {
  let view = null;
  let counts = {};
  let ahead = 0; // the server's clock minus this one, seconds
  let asked = 0;
  let taken = 0;
  let waits = 0;
  let timer = null;
  const listeners = new Set();
  const now = () => Date.now() / 1000 + ahead;

  function take(found) {
    view = found;
    const generated = epoch(found.generated);
    if (generated != null) ahead = generated - Date.now() / 1000;
    const next = countsByAgent(found.jobs || [], now());
    const refs = [...new Set([...Object.keys(counts), ...Object.keys(next)])].filter(
      (ref) => !sameCounts(counts[ref], next[ref]),
    );
    counts = next;
    sdk.state.slice('x.cluster-jobs').set({ rev: found.rev, view: found, counts });
    if (refs.length) sdk.badges.refresh(refs);
    for (const fn of [...listeners]) fn(view);
    clearTimeout(timer);
    const unasked = found.configured && (found.clusters || []).some((c) => !c.poll_ts);
    if (unasked && waits < NOT_YET_MS.length) timer = setTimeout(() => load(), NOT_YET_MS[waits++]);
  }

  /** `reading`: the page is looked at, so the server polls at its shorter interval. */
  async function load({ fresh = false, reading = false } = {}) {
    const turn = ++asked;
    const query = {};
    if (!fresh && view) query.since = view.rev;
    if (!reading) query.background = '1';
    const found = await sdk.api.get(`${API}/jobs`, query);
    // an answer that a later one has overtaken says nothing new
    if (turn < taken) return view;
    taken = turn;
    if (!found.unchanged) take(found);
    return view;
  }

  const quietly = () => load().catch((error) => console.warn('cluster jobs not loaded', error));

  return {
    version: '1.0',
    get: () => view,
    load,
    now,
    counts: () => counts,
    clusters: () => view?.clusters || [],
    async job(key) {
      const cut = key.indexOf('/');
      const path = [key.slice(0, cut), key.slice(cut + 1)].map(encodeURIComponent).join('/');
      try {
        return await sdk.api.get(`${API}/jobs/${path}`);
      } catch (error) {
        if (error.status === 404) return null;
        throw error;
      }
    },
    subscribe(fn) {
      listeners.add(fn);
      return () => listeners.delete(fn);
    },
    start() {
      sdk.events.on('x.cluster-jobs.changed', quietly);
      // what was said while the stream was down is asked for again
      sdk.state.subscribe(
        (s) => s.conn?.sse,
        (state, before) => {
          if (state === 'open' && before === 'down') quietly();
        },
      );
      quietly();
    },
  };
}
