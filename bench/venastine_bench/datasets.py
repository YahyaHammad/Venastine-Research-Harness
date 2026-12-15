"""Named benchmark suites, so a run says `tb41` instead of a registry id.

Each suite is a Harbor dataset, pinned so two runs months apart score the
same tasks: by a release tag where the publisher has one, otherwise by the
content digest the registry listed on 2026-12-12. A tag the publisher moves,
or `latest`, would change the tasks under a comparison without a word, so
none is used. Each trial also records its task's checksum, and `compare`
refuses to pair a task whose checksum differs between the two runs.

`smoke` is how many tasks a smoke run takes (Harbor's `--n-tasks`, which
takes the first tasks in the dataset's own order, so two smoke runs see the
same tasks). `tasks` is the registry's count on 2026-12-12.

`license` is the terms as the publisher states them, read on 2026-12-12
(bench/README.md, "Datasets"). Harbor downloads the tasks at run time; this
repository holds none of them. `needs` names what a suite asks of the host
beyond Docker, so a run on a laptop is not a surprise.

To add a suite, add an entry here; the README's table is checked against
this list by a test.
"""

from __future__ import annotations

from dataclasses import dataclass

TERMINAL = "Terminal and software engineering"
RESEARCH = "Research and science"


@dataclass(frozen=True)
class Suite:
    name: str
    dataset: str          # Harbor's org/name@tag or org/name@sha256:digest
    tasks: int            # tasks in the full suite, as the registry lists
    about: str
    license: str
    group: str = TERMINAL
    needs: str = ""
    smoke: int = 5


def _digest(name: str, digest: str) -> str:
    return f"{name}@sha256:{digest}"


SUITES = {suite.name: suite for suite in (
    # ---- Terminal and software engineering -------------------------------
    Suite("tb41", "terminal-bench/terminal-bench@4.1.0", 66,
          "Terminal-Bench 4.1: hard tasks in a terminal.",
          "Apache-2.0"),
    Suite("tb21", _digest("terminal-bench/terminal-bench-2-1",
                          "7d7bdc1cbedad549fc1140404bd4dc45e5fd0ea7c4186773687d177ad3a0699a"), 89,
          "Terminal-Bench 2.1: the release most published scores use.",
          "Apache-2.0"),
    Suite("tb21-hv", _digest("hack-verifiable-environments/hv-terminal-bench-2-1",
                             "fa8ff725f9f36399b02d9871ce319249e5b1df981363a3c0f54afed3e0348794"), 89,
          "Terminal-Bench 2.1 with hidden solutions and tests that record "
          "whether the agent opened them instead of solving the task.",
          "Tasks Apache-2.0 (Terminal-Bench 2.1); the variant states none"),
    Suite("fhe", _digest("frontier-harness-eval/frontier-harness-eval",
                         "96c9b81553f50d8fb0f843b2aaeb11e4fb4989767c28202fc7607a3a56abd594"), 62,
          "FrontierHarness Eval 1.1: 17 Terminal-Bench 4 and 45 Terminal-Bench "
          "2.1 tasks, chosen to compare agent harnesses on one model.",
          "Tasks Apache-2.0 (Terminal-Bench); the selection states none",
          needs="up to 8 hours a task"),
    Suite("lhtb", _digest("silrlab/long-horizon-terminal-bench-2.0",
                          "7ab245d0ff3c7d0fdf40f8e8387bc3ed596cb23641bfba3746dd2fc30d84d3e6"), 77,
          "Long-Horizon Terminal-Bench 2.0: work sustained over hundreds of "
          "steps, graded by hidden verifiers.",
          "Apache-2.0", needs="hours a task"),
    Suite("deepswe", _digest("datacurve/deep-swe-1-1",
                             "5affcd534fd90ac85d202d4c63f8b35ddc942140afdd5d60014a21365440a2f5"), 113,
          "DeepSWE 1.1: long software-engineering tasks in real repositories.",
          "None stated; held out and gated by its publisher"),
    Suite("swe-verified", _digest("swe-bench/swe-bench-verified",
                                  "b934b0cc3dc800fe945eaf9f1623329db97ee3133c706d20644524c7759fb341"), 500,
          "SWE-bench Verified: human-checked GitHub issues in Python repositories.",
          "Harness MIT; tasks under each repository's own license"),
    Suite("swe-pro", _digest("scale-ai/swe-bench-pro",
                             "88411d32ff27e53a4c1a7e29f0c2aeba180c8e5d60f221cab5ed56325f33549d"), 731,
          "SWE-bench Pro: long enterprise-style tasks in several languages.",
          "Harness MIT; tasks under each repository's own license"),
    Suite("swe-rebench", _digest("swe-rebench/swe-rebench-leaderboard",
                                 "ebe7444e313a0d8db94fa541139826eaebe2b0abcd4900c6f73e750494910dca"), 860,
          "SWE-rebench: Python issues collected monthly, so recent ones "
          "postdate a model's training data.",
          "CC-BY-4.0; tasks under each repository's own license"),
    Suite("harbor-index", _digest("harbor-index/harbor-index-1.0",
                                  "9d4514cb93f6fafd9cf8ff352c784495ab675176c7f09671db523bd19b663584"), 82,
          "Harbor-Index 1.0: 82 audited hard tasks drawn from 29 benchmarks "
          "(software, security, science, search, data).",
          "None stated; asks that tasks never enter training data"),
    # ---- Research and science ------------------------------------------
    Suite("tb-science", _digest("terminal-bench-science/terminal-bench-science",
                                "91531bf50016a7c64f6cc60794a17c64c6b2c14858a8ae0de39ca16f2abd611a"), 70,
          "Terminal-Bench-Science: research workflows across the life, "
          "physical, earth, mathematical and engineering sciences.",
          "Apache-2.0; asks that tasks never enter training data", group=RESEARCH),
    Suite("scienceagent", _digest("scienceagentbench/scienceagentbench",
                                  "e1b96865e47796cdfa47afae7b9bab3d4cf0cbea7d699e085ce660b716a57041"), 102,
          "ScienceAgentBench: data-driven discovery tasks from published papers "
          "in four disciplines.",
          "Code MIT; most tasks CC-BY-4.0; asks that the data not be reposted",
          group=RESEARCH),
    Suite("replication", _digest("replicationbench/replicationbench",
                                 "323a161d95ba985abfe8895fd6ca00bfb4233dad8a08adb6658e696bb2174f53"), 90,
          "ReplicationBench: reproduce the results of astrophysics papers.",
          "None stated", group=RESEARCH, needs="up to 6 hours a task"),
    Suite("mlgym", _digest("meta/mlgym-bench",
                           "4637b4f2a71602911c17071a66a039dac70a8b8ce2c582b0e114c9d3adf4b412"), 12,
          "MLGym-Bench: open-ended ML research tasks (vision, language, RL, "
          "game theory).",
          "Mostly CC-BY-NC-4.0: non-commercial use only", group=RESEARCH,
          needs="a GPU for some tasks", smoke=3),
    Suite("bixbench", _digest("futurehouse/bixbench-cli",
                              "a856307be0c75e7403e9113e65c986d897dead9dbe416f588cfc60a15f1b14c2"), 205,
          "BixBench (command-line variant): bioinformatics analyses with "
          "open answers.",
          "Apache-2.0; asks that tasks never enter training data", group=RESEARCH),
    Suite("sldbench", _digest("sldbench/sldbench",
                              "369ce8a4825cae7cfb75ef0f5886f3081f072123fd37630f6d6aeef8dec46089"), 8,
          "SLDBench: discover and extrapolate scaling laws from training runs.",
          "None stated", group=RESEARCH, smoke=3),
    Suite("autoresearch", _digest("bespokelabs/autoresearch-exam",
                                  "2fce3ba9a043341ee7caf302a1ba8305aeab1064e76d3d59b205243f00021b34"), 29,
          "AutoResearch Exam: improve on and generalise open-ended ML research "
          "tasks.",
          "Apache-2.0 (the publisher's repository)", group=RESEARCH, needs="a GPU for some tasks"),
    Suite("gaia", _digest("gaia/gaia",
                          "bbc356f476e0b70ba77da11a9be7d6345918d1e4a2daade0d6dfb82ee6f7b761"), 165,
          "GAIA: multi-step questions that need web search, files and tools.",
          "None stated; gated; asks that questions not be reposted where "
          "crawlers can read them", group=RESEARCH, needs="the web"),
    Suite("deepsearchqa", _digest("kgmon/deepsearchqa",
                                  "137df55552cd22440b9a1284609980d1e76920350dd1bf9f38aaa4380da57d15"), 900,
          "DeepSearchQA: hard multi-step information-seeking questions for "
          "deep-research agents.",
          "Apache-2.0 (Google's DeepSearchQA; the adaptation states none)", group=RESEARCH, needs="the web"),
)}


def get(name: str) -> Suite:
    try:
        return SUITES[name]
    except KeyError:
        known = ", ".join(sorted(SUITES))
        raise ValueError(f"unknown suite {name!r}; known: {known}") from None
