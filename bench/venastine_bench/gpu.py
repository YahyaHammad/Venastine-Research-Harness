"""Tasks that ask for a GPU, so a run leaves them out unless told to.

ROADMAP_v4 §167, the GPU decision. A task asks for GPUs in its task.toml
(`[environment] gpus = N`). On a machine with no NVIDIA runtime Docker
cannot start its container, and the trial ends as an infrastructure
error that says nothing about the agent (the first smoke run on the VPS:
fp8-rmsnorm-gemm, "could not select device driver nvidia").

`run` leaves those tasks out unless `--gpu` is given, on every machine,
GPU or not. Deciding by whether this machine has a GPU would let one
command run different tasks on different machines, and two runs compared
on different task sets is the drift the runner exists to prevent. The
tasks left out are printed and saved beside the job's results, so a
report says what was not run.

Finding them means reading each task's task.toml, so the suite's task
folders are fetched first, into Harbor's own cache, where `harbor run`
then finds them. A run on a smoke subset still reads the whole suite:
the first N tasks are counted after the GPU tasks are left out, so a
smoke run takes the first N that can run.
"""

from __future__ import annotations

import asyncio
import glob
import tomllib
from pathlib import Path


def needs_gpu(task_toml: str) -> bool:
    """Whether a task.toml asks for at least one GPU."""
    environment = tomllib.loads(task_toml).get("environment") or {}
    gpus = environment.get("gpus") if isinstance(environment, dict) else None
    return isinstance(gpus, int) and not isinstance(gpus, bool) and gpus > 0


def exclude_args(names) -> list[str]:
    """Harbor's `-x` for each name. Harbor matches `-x` as a glob, so a
    name is escaped and leaves out that task and no other."""
    args = []
    for name in names:
        args += ["-x", glob.escape(name)]
    return args


def _gpu_names(tasks) -> list[str]:
    """The names, from (name, task folder) pairs, of tasks that ask for a
    GPU. A folder with no readable task.toml is not counted as one:
    Harbor will refuse it on its own terms."""
    found = []
    for name, folder in tasks:
        try:
            text = (Path(folder) / "task.toml").read_text(encoding="utf-8")
            if needs_gpu(text):
                found.append(name)
        except (OSError, tomllib.TOMLDecodeError):
            continue
    return sorted(found)


def _local_tasks(path: Path) -> list[tuple[str, Path]]:
    """A local task folder, or a folder of them, as Harbor's `-p` reads it:
    a task is named by its folder."""
    path = path.expanduser().resolve()
    if (path / "task.toml").is_file():
        return [(path.name, path)]
    return [(child.name, child) for child in sorted(path.iterdir())
            if (child / "task.toml").is_file()]


async def _dataset_tasks(dataset: str) -> list[tuple[str, Path]]:
    """The tasks of a registry dataset (`org/name@ref`), fetched into
    Harbor's cache, as (the name `-x` matches, the local folder)."""
    # Harbor is imported here, not at the top: the scoring and comparing
    # commands, and their tests, run without it.
    from harbor.models.job.config import DatasetConfig
    from harbor.tasks.client import TaskClient

    name, _, ref = dataset.partition("@")
    config = (DatasetConfig(name=name, ref=ref or "latest") if "/" in name
              else DatasetConfig(name=name, version=ref or None))
    return await _config_tasks(config, TaskClient())


async def _config_tasks(config, client) -> list[tuple[str, Path]]:
    """The tasks of one Harbor DatasetConfig, fetched by `client`."""
    ids = [task.get_task_id() for task in await config.get_task_configs()]
    downloaded = await client.download_tasks(ids)
    # download_tasks returns its results in the order of the ids it took.
    return [(task_id.get_name(), result.path)
            for task_id, result in zip(ids, downloaded.results, strict=True)]


def find(dataset: str | None = None, path: Path | None = None) -> list[str]:
    """The names of the tasks in a suite or a local folder that ask for a
    GPU. Raises if the suite cannot be read: a run that cannot tell which
    tasks need a GPU stops rather than guessing."""
    if path is not None:
        return _gpu_names(_local_tasks(path))
    if dataset is None:
        raise ValueError("a dataset or a path is needed")
    return _gpu_names(asyncio.run(_dataset_tasks(dataset)))
