// What the plugin adds to the web page: the Jobs page (also a panel of workspaces), the card
// badge, the chat chip, the filter field, the drag of a job and the service `cluster-jobs.data`.

import { cardBadge, chatChip, clusterField } from './chips.js';
import { createData } from './data.js';
import { load } from './dom.js';
import { PATH, badgeCount } from './jobslogic.js';

// the old program's glyph for jobs: two bars of a queue
const ICON = { url: new URL('jobs.svg', import.meta.url).href };

export function register(sdk) {
  const data = createData(sdk);
  sdk.services.provide('cluster-jobs.data', data, '1.0.0');
  const add = (point, item) => sdk.points.contribute(point, item);
  add('core.pages', {
    id: 'cluster-jobs',
    title: 'Jobs',
    icon: ICON,
    key: 'g j',
    route: PATH,
    section: 'more',
    order: 40,
    ownHeader: true,
    // running, and failures not yet seen on the page
    count: () => badgeCount(data.get()?.jobs || [], load('seen', [])),
    load: () => import('./page.js').then((module) => module.pageView(data)),
  });
  add('core.panels', {
    type: 'cluster-jobs.jobs',
    title: 'Jobs',
    icon: ICON,
    multiple: false,
    defaultState: { filter: {} },
    load: () => import('./page.js').then((module) => module.panelView(data)),
  });
  add('core.badges', { id: 'cluster-jobs.card', place: 'card', render: cardBadge(data) });
  add('core.chat_slots', { id: 'cluster-jobs.chip', place: 'header', mount: chatChip(data, sdk) });
  add('core.filter_fields', clusterField(data));
  add('core.drag_kinds', {
    id: 'job',
    token: '@job:',
    preview: (payload) => payload.label || payload.id,
  });
  add('core.commands', {
    id: 'cluster-jobs.open',
    label: 'Open cluster jobs',
    palette: 'jobs',
    group: 'Cluster jobs',
    scope: 'global',
    run: () => sdk.nav.go(PATH),
  });
  data.start();
}
