# 4 — Local (`file://`) dataloader

## Setup

1. No host prerequisite: local dataloaders need neither `fuse` nor the `rclone`
   Docker volume plugin, they are plain bind mounts.

2. Define the dataloader. `src` points at a host directory, `dst` is the mount
   point the task sees at the filesystem root: `dst=local_directory` is
   available as **`/local_directory`** inside the task.

   ```sh
   # this example reads README.md from the repository root
   qall dataloader add local_spec file://$PWD/qall/ local_directory

   # or store it in the current project's .qall.yml instead
   qall dataloader add local_spec file://$PWD/qall/ local_directory --current-project
   ```

   `dst` must be a relative sub-directory of the container filesystem: `/`,
   `..`, and the daemon's own paths (`/workdir`, `/registry`, `/run/secrets`,
   `/proc`, `/sys`, `/dev`) are rejected.

3. Run the workflow locally (daemon path):

   ```sh
   qall run qall/examples/4_local_dataloader/main.py --local
   ```

   The task lists `/local_directory` and prints the content of its `README.md`.

   The run first re-checks the dataloader (the `qall dataloader validate` probe)
   and fails early — before the daemon or any container starts — if the host
   directory is missing or unreadable. Use `--skip-dataloader-check` to bypass
   that check.

## Behaviour

Local dataloaders are mounted **read-only** at `/<dst>`, exactly like the `dst`
contract of remote dataloaders. This is deliberate: a task can never modify or
delete the host data a local dataloader exposes, whatever the mount options of
the source directory are.

Writes to the mount fail with a read-only filesystem error; write task outputs
to `/workdir` (the shared per-run filesystem) instead.

> **Potential follow-up:** read-write local bind mounts (opt-in, per dataloader)
> could be added later once read-only behaviour has been thoroughly tested.
> Until then, `ReadOnly` is hard-coded to `true` by the daemon for every local
> source.
