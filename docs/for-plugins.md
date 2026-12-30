# orberad-cluster-jobs for other plugins

## Service `cluster-jobs.jobs` 1.0

```python
jobs = api.services.get("cluster-jobs.jobs", ">=1.0,<2")   # in on_ready; None: not installed
```

```python
class JobsService:
    version = "1.0"
    def configured(self) -> bool
    def view(self, *, clusters: list[str] | None = None, fresh: bool = False, viewer: bool = False) -> dict
    def job(self, key: str, *, fill: bool = False) -> dict | None      # fill adds "efficiency"
    def refresh(self, clusters: list[str] | None = None) -> dict       # {"refreshing": [names], "throttled": [{"cluster", "retry_s"}]}
    def counts(self) -> dict[str, dict]     # ref -> {"running", "pending", "failed24", "clusters": [names]} for submitter and tracker
    def clusters(self) -> list[dict]        # [{"name", "label", "colour", "scheduler", "capacity", "stale", "ok_ts"}]
    def stats(self) -> dict[str, dict]      # cluster -> {"running", "pending", "done24", "failed24", "oldest_wait_s", "attributed"}
    def guide(self) -> str                  # the agent guide
```

Methods do not raise for a missing cluster; `job` answers `None` for an unknown key; `refresh` does not block.
`view(fresh=True)` may block for up to 35 s. `job(fill=True)`, and a machine that asks a collector and has heard
nothing yet, wait for the answer too.

A **view** is `{"v": 1, "rev", "generated", "configured", "collector", "errors", "clusters", "jobs"}`.

A **job** has: `key` (`cluster1/1001`), `cluster`, `id`, `array_parent`, `array_task`, `array_n`, `state`,
`state_class` (`pending running done failed cancelled other`), `reason`, `queue`, `account`, `qos`, `nodes`, `cpus`,
`gpus`, `mem`, `limit_s`, `left_s`, `elapsed_s`, `submit`, `start`, `end`, `eta`, `dependency`, `nodelist`,
`comment`, `name`, `workdir`, `local_workdir`, `stdout`, `stderr`, `exit`, `exit_ok`, `token`, `host`, `pid`, `cmd`,
`verified`, `source`, `parse_error`, `raw`, `agent` (`null` or `{"ref", "via", "level", "why"}`), `tracked_by`, `also`,
`note`, `project`, `notify`, and `candidates` only when several agents tie. Times are ISO 8601 UTC.

A **cluster row** has: `cluster`, `label`, `colour`, `scheduler`, `stale`, `error`, `ok_ts`, `poll_ts`, `source`
(`live cached snapshot never`), `truncated`, `parse_errors`, `history_ok`, `throttled_until`, `capacity`, `counts`,
`used`, `oldest_wait_s`, `attributed`, and `snapshot_age_s` when the rows come from a snapshot file.

With `viewer=True` paths, `note`, `comment`, `dependency`, `cmd`, `token`, `raw` are `None`, `agent.why` is empty and
error texts are replaced.

## Events

On the bus (`api.bus.subscribe`), and in the browser with the prefix `x.`:

- `cluster-jobs.changed`: `{"v": 1, "rev", "clusters": [{"cluster", "stale", "ok_ts", "poll_ts"}]}`
- `cluster-jobs.transition`: `{"v": 1, "key", "cluster", "id", "event": "started|finished|failed|vanished|summary",
  "state_class", "state", "agent", "tracked_by"}`

The journal gets `x.cluster-jobs.job` with `{"key", "event", "state", "agent"}`.

## Browser service `cluster-jobs.data` 1.0

```js
{ version: '1.0',
  get(),                     // the last view (viewer-redacted on viewer devices) or null
  load({fresh} = {}),        // Promise<view>; fresh: the whole view even when unchanged (no new poll)
  counts(),                  // {ref: {running, pending, failed24, clusters}} from the last view
  clusters(),                // array of cluster rows
  job(key),                  // Promise<job|null>
  subscribe(fn) }            // fn(view) after each change; returns unsubscribe
```

Its state is also in the slice `x.cluster-jobs` (`{rev, view, counts}`). Code that cannot reach the service uses
`GET /api/x/cluster-jobs/jobs` and listens to `x.cluster-jobs.changed`; the JSON is the same.

## Compatibility

New keys raise the minor version of a service; removing or renaming a key raises the major. Every payload carries
`"v": 1`.
