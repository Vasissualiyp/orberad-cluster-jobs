# orberad-cluster-jobs

A plugin for orberad (`plugin.toml`, `src/orberad_cluster_jobs/`). It uses only the interfaces documented in the base's
`docs/interfaces.md`; it never edits the base.

- Checks: `scripts/check fast` before every commit, `scripts/check e2e [files]` for the browser.
- `scripts/sizes` runs in `scripts/check fast`.
- Python modules at most 400 lines, JavaScript modules at most 400 (600 fails), functions at most 80.
- Text of agents and names reach the page as text nodes only.
- Examples use `alice`, `box1`, `cluster1`, `acct-a`, `demo-project`, `192.0.2.x` and `example.com`; no personal data anywhere.
- Scheduler output in tests is invented from the documented formats of Slurm and PBS, never copied from a real system.
- The plugin only reads: every command it runs on another machine is a constant with validated arguments.
