"""How long a benchmark trial may go on, kept free of Harbor so the CLI
and the report can read it on the harness's own Python.

ROADMAP_v4 §15x, the step-cap decision. The harness stops a turn after
`max_iterations` steps, 100 in config.yaml: a figure for a person at a
terminal, who can tell it to go on. A benchmark task has nobody to say
that, and the first DeepSeek trials on the owner's machine all stopped
at 100. A trial gets 2500 unless `run --max-iterations` names another:
enough for a long task to finish, and still an end to a loop on a task
whose task.toml sets no time limit (Harbor allows that).
"""

DEFAULT_MAX_ITERATIONS = 2500
