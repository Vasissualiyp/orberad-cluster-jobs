# orberad-cluster-jobs

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

A plugin of [Orberad](https://github.com/Vasissualiyp/orberad): one list of your batch jobs on all your
clusters, beside the agents that submitted them.

![The Jobs page: a block per cluster with counts and capacity, one row per job with its agent](docs/screenshots/page.png)

## What it does

- Reads Slurm and PBS over ssh with your own keys, and follows tagged plain processes on interactive machines.
- Shows every job of your cluster accounts on one page: a block per cluster with its freshness, counts and capacity;
  filters, sorting, columns, folded arrays, the recent history, a detail sheet, and cards on a phone.
- Says which agent submitted each job and how sure that is (registered by the agent, stamped on the job, or inferred
  from folders and times).
- Puts the counts on agent cards and in the chat header, adds `cluster:` to the fleet filter, and lets you drag a job
  into a message, where it becomes `@job:cluster1/1001` with the job's facts for the agent.
- Lets an agent wait for its jobs without polling, and (both off by default) tells the agent and you when one ends.

It only reads. It never submits, changes or cancels a job. With nothing configured it polls nothing and runs no ssh.

## What you need

- Orberad 1.13 or newer (below 2), and `ssh` on the machine that polls.
- An account on each cluster, reached with your own ssh keys: every alias you name must work without a prompt
  (BatchMode), so no password, passphrase or host key question.
- Slurm or PBS commands that a non-interactive ssh session finds. Try `ssh cluster1-login squeue --version` (or
  `qstat --version`). If that says `command not found`, set the PATH for non-interactive shells on the cluster.
- Optional: the plugin [ssh-gateways](https://github.com/Vasissualiyp/orberad-ssh-gateways), for a `transport` on a
  cluster.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad).
2. Add the plugin:

   ```sh
   orberad plugin add https://github.com/Vasissualiyp/orberad-cluster-jobs
   ```

3. Name a cluster in `~/.config/orberad/config.toml`:

```toml
[plugins.cluster-jobs]
timezone = "UTC"

[[plugins.cluster-jobs.clusters]]
name = "cluster1"
scheduler = "slurm"
ssh = "cluster1-login"      # an alias of your ~/.ssh/config that works with BatchMode
```

4. Run `orberad web restart`.
5. Open **Jobs** (`g` then `j`; under More on a phone), or run `orberad cluster-jobs ls --fresh`.

With `collector` set, install the plugin on that machine and on the others.

**From a checkout** instead of `orberad plugin add`, name the directory in `config.toml`, then restart:

~~~toml
[plugins]
paths = ["/home/alice/src/orberad-cluster-jobs"]
~~~

**Update, switch off, remove:**

```sh
orberad plugin update cluster-jobs
orberad plugin disable cluster-jobs       # and: orberad plugin enable cluster-jobs
orberad plugin remove cluster-jobs        # keeps its settings and state; --purge deletes them
orberad web restart                # after any of these
```

A directory named in `paths` cannot be removed with `remove`: take it out of the file. See
[Plugins](https://github.com/Vasissualiyp/orberad/blob/main/docs/plugins.md).

## Use it

Press a job to see its folders, output files, efficiency and agent. A Jobs panel can stand in a workspace beside a
chat.

<p>
  <img src="docs/screenshots/detail.png" width="55%" alt="The detail of one job: resources, folders, output files and the agent">
  <img src="docs/screenshots/phone.png" width="28%" alt="The jobs as cards on a phone">
</p>

The pictures show invented clusters and jobs.

In a terminal:

```
orberad cluster-jobs ls [--state S] [--cluster C] [--agent REF] [--fresh]   # no subcommand: ls
orberad cluster-jobs show CLUSTER/ID
orberad cluster-jobs refresh [CLUSTER ...]
orberad cluster-jobs watch CLUSTER/ID... [--until done|start|change] [--timeout 3600] [--every S]
orberad cluster-jobs register --cluster C --id ID [--agent REF] [--notify] [--track]
orberad cluster-jobs gc                       # drop old registrations
orberad cluster-jobs guide                    # how agents use this
```

`register` also takes `--note`, `--name`, `--workdir`, `--script`, and for a process `--host`, `--pid`, `--started` and
`--cmd`; `--help` describes each.

### How agents use it

`orberad cluster-jobs guide` (and the tool `cluster-jobs_guide`) prints the text they read. In short:

- After `sbatch` or `qsub` they register the job: the tool `cluster-jobs_register`, or `orberad cluster-jobs register`.
  Before the id is known they register the folder and script, and put the token they get in `--comment` (Slurm) or
  `-v ORBERAD_JOB_TOKEN=...` (PBS).
- They register a long process on an interactive node with its node, pid and start time.
- They wait with `orberad cluster-jobs watch` and do not poll the scheduler.
- They read with `cluster-jobs_list` and `cluster-jobs_job`.

An agent registers only its own jobs. It cannot force a poll over MCP, change settings or make the plugin contact a
machine that is not listed.

## Settings

All under `[plugins.cluster-jobs]` in `config.toml`; the smallest that works is under "Install". Everything, with the defaults:

```toml
[plugins.cluster-jobs]
collector = ""              # machine of your orberad inventory that polls for all; empty: this one
timezone = "UTC"            # of scheduler times without a zone
ttl_s = 120                 # a result older than this is polled again when asked
force_min_s = 20            # the least time between two polls of a login node
watch_s = 120               # poll interval while the page is looked at, or somebody waits to be told
idle_s = 900                # poll interval while a browser is merely connected
history_hours = 48          # how long ended jobs stay
max_jobs = 3000             # rows kept per cluster
notify_agent = false        # type a [job-event ...] line into the agent's pane
notify_owner = false        # send a core notification (cluster, id and state only)

[[plugins.cluster-jobs.paths]]     # the same folder on the cluster and here
cluster = "/scratch/alice"
local = "/home/alice/src"
only = "cluster1"                  # optional: for this cluster only

[[plugins.cluster-jobs.clusters]]
name = "cluster1"                  # lower case letters, digits and -
scheduler = "slurm"                # slurm, pbs or processes
ssh = "cluster1-login"             # an ssh alias, or host = "box2" for a machine of your inventory
logins = ["cluster1-login2"]       # tried when the first does not answer
accounts = ["acct-a"]              # empty: every account your jobs run under
label = "Cluster 1"
colour = "#4e79a7"
capacity = { nodes = 64, cpus = 2048, gpus = 16 }
min_interval_s = 0                 # a floor of its own for a login node that must be spared
timezone = "UTC"                   # of this cluster's times, if not the one above
csv = ["/scratch/alice/jobs.csv"]  # on the cluster: columns job_id, project, note
snapshot_file = "/scratch/alice/queue.txt"   # on the cluster: read when the live poll fails

[[plugins.cluster-jobs.clusters]]
name = "cluster2"
scheduler = "pbs"
ssh = "cluster2-login"
queues = { gpuq = "cluster2-gpu" } # show a queue as a cluster of its own

[[plugins.cluster-jobs.clusters]]
name = "interactive1"
scheduler = "processes"            # long processes that agents register
nodes = ["node01", "node02"]       # only these are ever contacted
node_ssh = "{node}"                # the alias of a node

[plugins.cluster-jobs.model_fallback]
enabled = false                    # ask your own command about jobs nothing else explains
command = []                       # for example ["my-model-command"]: prompt on stdin, JSON on stdout
per_run = 3
daily_max = 40
timeout_s = 60
```

A `transport` on a cluster names a transport of the ssh-gateways plugin; without that plugin the cluster shows an
error and the others work. A bad entry is left out and named on the page and by `orberad cluster-jobs ls`.

**Who may change what**

| settings | where |
|---|---|
| `collector`, `clusters`, `paths`, `model_fallback` | `config.toml` only: they say which machines are contacted and what runs, so the web refuses them |
| `timezone`, `ttl_s`, `history_hours`, `force_min_s`, `watch_s`, `idle_s`, `max_jobs`, `notify_agent`, `notify_owner` | `config.toml` or the Settings page; read at the next start |

With `collector` set, the collector polls, the others ask it and keep what they heard while it cannot be reached.

## Privacy and security

- **What leaves your machine:** the ssh connections you configured, and nothing else. No telemetry. With
  `model_fallback` switched on, job names, folders and notes, and the reference, folder, task, title and project of
  a few candidate agents go to the command you named; what that sends on is up to it.
  That text was partly written by agents and jobs: name a command that answers without tools and without your MCP
  servers.
- **What runs on a cluster:** fixed scripts with `squeue`, `sacct`, `scontrol`, `qselect`, `qstat`, `ps` and reading
  the files you named. Their arguments are checked before the call. Nothing typed in a browser reaches a shell.
- **What is read from PBS variables:** only the submit folder and the job's token; the rest is dropped at once.
- **What is stored:** job names, paths, notes and registrations in Orberad's state folder, readable by you only.
- **Viewer devices** see the list without paths, comments, notes, commands, tokens or error texts.
- **A dragged job** puts its facts, paths included, into the agent's conversation when you send the message.
- **Scheduler text** (job names and so on) is cleaned, capped and shown as text; agents are told it is data.
- A plugin runs with all your rights. Read what you install.

## Limits / not verified yet

- The tests use stand-in programs for ssh and the schedulers. No real cluster is part of them.
- The attribution of a job to an agent can be a guess; the page marks how sure it is.
- A bad entry in the settings is left out and named on the page and by `orberad cluster-jobs ls`.

## For other plugins

The service `cluster-jobs.jobs` 1.0, events and the browser service `cluster-jobs.data`:
[docs/for-plugins.md](docs/for-plugins.md).

## Development

```
git clone https://github.com/Vasissualiyp/orberad-cluster-jobs && cd orberad-cluster-jobs
python -m venv .venv
.venv/bin/pip install -e "../orberad[dev]" -e ".[dev]"
.venv/bin/python -m pytest            # browser tests included; no PYTHONPATH needed
scripts/check fast                    # ruff, eslint, prettier, sizes, unit and JavaScript tests
```

The browser tests need Playwright's browsers (`.venv/bin/python -m playwright install chromium`, or core's
`nix develop`) and `tmux`; the lint and JavaScript tests need Node. The tests contact no cluster: stand-in programs in
`tests/standins/` play the schedulers and ssh. To look at the page with invented clusters, link the plugin in a
scratch set-up and serve the fixture:

```
export ORBERAD_HOME="$(mktemp -d)"
orberad plugin add . --yes
orberad web serve --fixture
```

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
