"""config_catalog.py -- what each setting is for: its group, its level and one plain line.

ROADMAP_v4 §177 (CV1, CV15). `/config`'s list and search are drawn from this
table, and so is anything else that shows settings by group. A test holds it
against `config_schema.HarnessConfig` in both directions and in order, so a
key cannot be added without saying where a person finds it and what it does.

STDLIB ONLY and nothing first-party: `config_schema` stays the reader and
this stays words. A summary says what the setting DOES, in words someone who
has not read the code uses, because the search box looks through it. What a
value may be comes from the schema and why it is what it is from
CONFIG_ARCHITECTURE.md; neither is repeated here.

`everyday` is what `/config` shows first. `advanced` settings are under "Show
all settings", in the same groups and in the same search: advanced, never
hidden.
"""

from __future__ import annotations

from typing import NamedTuple

EVERYDAY = "everyday"
ADVANCED = "advanced"

#: The groups in the order `config.yaml` and `/config` use, each with the
#: line shown under its name.
GROUPS = {
    "Models": "Which models the harness calls, and how",
    "Spending and limits": "Ceilings on tokens, steps and data",
    "Research": "How a research run checks, revises and reports",
    "Sources and search": "Where sources come from and how they are scored",
    "Protection": "What stops to ask you, and what is refused",
    "Tools": "Which tools the agent may use, and plugins",
    "Shell and sandbox": "Where commands run and how much they may use",
    "Files and workspace": "The folder the agent works in, and file limits",
    "Conversations and memory": "Condensing long chats, memories, checklists",
    "Agents": "Agents you switch between, and subagents",
    "Connections": "MCP servers and sign-ins",
    "Display": "How the terminal app looks",
}


class Setting(NamedTuple):
    group: str
    level: str
    summary: str


def _rows(group: str, level: str, text: str) -> dict:
    """`name: summary` lines, as a table's rows."""
    rows = {}
    for line in text.strip().splitlines():
        name, _, summary = line.strip().partition(": ")
        rows[name] = Setting(group, level, summary)
    return rows


SETTINGS: dict[str, Setting] = {
    **_rows("Models", EVERYDAY, """
        default_provider: The provider used when a launch names none
        default_model: The model used when a launch names none
        effort: How hard the model thinks before it answers
        max_output_tokens: The longest single reply, thinking included
        critic_model: A second model that checks a research run's claims
        embedder_model: The model that compares claims with source text
        fallback_model: A second model for a reply its provider stops
        ensemble_mode: Draft research with several models and compare them
        ensemble_models: The models that ensemble mode drafts with
    """),
    **_rows("Models", ADVANCED, """
        model_call_max_retries: Extra tries when a provider fails for a moment
        model_call_retry_base_delay_s: The wait before the first of those tries, in seconds
        model_call_read_timeout_s: How long a model may go silent before a try is given up
        default_context_window: The context window assumed for a model nothing else knows
        models: Your own facts about models: context window, effort levels, similarity band
    """),
    **_rows("Spending and limits", EVERYDAY, """
        max_token_budget: The most tokens one turn or research pass may be billed
        max_steps: The most steps an agent takes in one turn
        network_window_hours: The rolling window that the data limits below count over
        network_limit_tools_mb: The most data tools may download and send in that window
        network_limit_provider_mb: The most data model calls may use in that window
        network_limit_mcp_mb: The most data MCP servers may use in that window
    """),
    **_rows("Research", EVERYDAY, """
        report_style: Whether report.md is the written-up claims or the marked draft
        research_revision_rounds: How many times a weak claim is revised and checked again
        research_review: Review a finished run and suggest corrections
        research_approval_mode: Whether research asks you about each gated tool call
        research_unattended: Run research without asking you anything
        persist_source_text: Keep the text of each source beside its score
    """),
    **_rows("Research", ADVANCED, """
        research_format_retries: Extra tries when a pass answers in the wrong format
        research_claims_per_call: How many claims one checking call covers
        research_max_granted_calls: The most tool calls you can approve ahead for one run
        wanted_sources_wait_s: How long a run waits for an answer about sources it could not read
        wanted_sources_retry_parallel: How many of those sources are fetched again at once
        max_review_findings: The most findings kept from one review
        max_review_refinements: How often one finding may be refined
        plan_wider_queries: Also search in the words another field would use
        read_whole_sources: Tell the draft to read each source it relies on in full
        read_pages_together: Ask for all needed pages of a long document in one reply
        recheck_conclusions: Revise a conclusion that rests on a weak claim once more
        synthesis_outline: Give the write-up the draft's outline to follow
        completeness_lineage: Check for missing lines of work around the papers read
        lineage_max_seeds: How many of a run's papers that map starts from
        lineage_citers_per_seed: How many citing papers are kept for each of them
        lineage_field_works: How many papers from the wider field the report lists
        lineage_field_min_citers: How many kept papers must cite one for it to be listed
        lineage_group_min_share: The overlap that makes two papers one literature, as a share
        lineage_group_min_works: The overlap that makes two papers one literature, in papers
        lineage_nearby_groups: How many nearby lines of work the report lists
        confidence_grounding_weight_factor: How much source support counts in a claim's score
        confidence_critic_weight_factor: How much the critic counts in a claim's score
        confidence_assumption_flag_penalty: What each flagged assumption takes off the score
        confidence_non_factual_score_cap: The highest score for a claim never checked against sources
        confidence_source_quality_floor: The least that support from a weak source is worth
        confidence_authority_full_credit: How trusted a source must be to count in full
        confidence_grounding_weights: What supported, partly supported and unsupported are worth
        confidence_tier_thresholds: The scores at which a claim is called high, medium or low
    """),
    **_rows("Sources and search", EVERYDAY, """
        scholar_lookup: Look papers up in OpenAlex to score and connect them
        scholar_mailto: An email address sent to OpenAlex, for steadier service
        respect_robots_txt: Follow a website's rules on automated reading
    """),
    **_rows("Sources and search", ADVANCED, """
        fetch_max_html_mb: The most downloaded of one web page
        fetch_max_pdf_mb: The most downloaded of one PDF
        site_request_gap_s: The shortest wait between two requests to one website
        scholar_api_url: Where the OpenAlex service is
        scholar_timeout_s: How long one OpenAlex request may take
        scholar_max_retries: Extra tries for a failed OpenAlex request
        scholar_retry_base_delay_s: The wait before the first of those tries, in seconds
        scholar_cache_ttl_s: How long an OpenAlex answer is remembered
        scholar_venue_weight: How much the journal or conference counts in a paper's score
        scholar_citation_weight: How much citations count in a paper's score
        scholar_author_weight: How much the authors' record counts in a paper's score
        scholar_h_saturation: The h-index at which an author earns full credit
        scholar_min_cohort_size: How many similar papers a citation ranking needs
        scholar_min_citation_age_days: How old a paper must be before its citations count
        scholar_retracted_authority: The score given to a retracted paper
        default_domain_authority: The score of a website nothing else knows
        authority_adjustment_cap: How far a stated reason may move a source's score
        source_window_chars: The size of each piece of a source that is compared with a claim
        source_max_windows: How many pieces of one source are compared
        source_claim_min_chars: Shorter claims are searched with their subject added
        source_top_k: How many of the best pieces decide a source's match
        sites: Your own trust scores for websites, kinds of site and publications
    """),
    **_rows("Protection", EVERYDAY, """
        preset: Set every protection and tool switch at once
        shell_approval_mode: When a shell command stops to ask you
        allow_git_writes: Let the agent change the project's .git folder
        redact_tool_outputs: Remove passwords and keys from what tools return
    """),
    **_rows("Protection", ADVANCED, """
        approval_wait_s: How long a question about a tool call waits for you
        file_link_escape: What to do with a file link that leads out of the workspace
        file_outside_warning: Warn on every question about a file outside the workspace
        file_hook_write: What to do with a change to a file that git runs
        shell_classifier_style: How to talk to the model that judges shell commands
        shell_classifier_url: Where the model that judges shell commands is
        shell_classifier_model: Which model judges shell commands
        shell_classifier_credential: Whose key is sent to that model
        shell_classifier_timeout_s: How long a command waits for its verdict
        shell_classifier_on_fail: What happens to a command that model turns down
        shell_classifier_min_containedness: How contained a command must look to run unasked
        shell_classifier_max_risk: How risky a command may look and still run unasked
        shell_classifier_max_modification: How much a command may change and still run unasked
        shell_classifier_max_network: How likely a command may be to use the network and still run unasked
        read_only_commands: Commands that only look, and run without asking
        network_allowed_commands: Commands that get network access in the sandbox
    """),
    **_rows("Tools", EVERYDAY, """
        tools: Whether each tool is disabled, asks first or is allowed
    """),
    **_rows("Tools", ADVANCED, """
        plugins_enabled: Load the plugins you installed
        plugin_marketplace: The GitHub repository that /plugin install reads
        plugin_tool_isolation: Where a plugin's own code runs
    """),
    **_rows("Shell and sandbox", EVERYDAY, """
        host_commands: Let the agent use this computer's own shell, outside the sandbox
        host_fallback: Use this computer's own shell when no sandbox answers
        wsl_commands: Let the agent run commands in WSL
        ssh_commands: Let the agent run commands on the computer you chose with /ssh
        sandbox_image: The container image that commands run in
        shell_timeout_s: How long one command may run
    """),
    **_rows("Shell and sandbox", ADVANCED, """
        host_inherit_environment: Give this computer's shell your environment, keys included
        host_no_limits: Lift the processor, memory and file limits on this computer's shell
        shell_memory_mb: How much memory a command may use
        host_cpu_s: Processor time for a command on this computer (Linux and macOS)
        sandbox_max_pids: How many processes a sandboxed command may start
        shell_min_free_disk_mb: Stop a command before the disk has less than this free
        shell_max_disk_growth_mb: Stop a command that has used more disk than this
        shell_max_file_mb: The largest file a command may write
        sandbox_no_new_privileges: Stop programs in the sandbox from gaining more rights
        sandbox_drop_capabilities: Take every special right from root in the sandbox
        sandbox_run_as_user: Run sandboxed commands as you and not as root
        sandbox_read_only_root: Make the sandbox's own files read-only
        sandbox_drop_mknod_setfcap: Stop the sandbox from making device files or privileged programs
        sandbox_pass_proxy: Give networked commands this computer's proxy settings
        shell_binary: The shell program used, or empty to find one
        wsl_distro: The WSL distribution used, or empty for the default
        ssh_binary: The ssh program used, or empty for the system's own
        shell_session_timeout_cap_s: How long a background command may run
        shell_session_idle_timeout_s: How long an interactive shell may sit unused
        shell_session_max_live: How many background commands may run at once
        shell_session_max_consecutive_wakes: How often finished commands may wake the agent without you
        shell_session_output_head_chars: How much of a background command's first output is kept
        shell_session_output_tail_chars: How much of its latest output is kept
    """),
    **_rows("Files and workspace", EVERYDAY, """
        workspace_dir: The folder the agent may write in without asking
    """),
    **_rows("Files and workspace", ADVANCED, """
        workspace_is_project: Treat that folder as the project, wherever you launch from
        db_path: The file your conversations are kept in
        max_file_size_bytes: The largest file the agent opens or writes
        max_read_lines: The most lines one file read returns
        max_read_chars: The most text one file read returns
        max_tool_output_chars: The most text a command, an MCP server, a plugin or a maths tool returns
        max_image_bytes: The largest image the agent is shown
        tool_compute_timeout_s: How long a maths tool or a PDF read may take
        tool_compute_memory_mb: How much memory a maths tool or a PDF read may use (Linux and macOS)
        initializer_agent: The agent that /init runs
        init_read_chars: The most text /init reads from one file
        init_max_steps: The most steps /init takes when its agent says nothing
        init_max_hub_chars: The largest AGENTS.md that /init revises
        init_diff_shown_lines: How much of its changes /init shows before asking
    """),
    **_rows("Conversations and memory", EVERYDAY, """
        compaction_trigger_tokens: How long a chat gets before its older part is condensed
        compaction_strength: How short the condensed part is
        max_injected_memories: How many memories a chat starts with
    """),
    **_rows("Conversations and memory", ADVANCED, """
        forget_memories: Whether the model may ask to forget a memory that no longer applies
        compaction_trigger_fraction: The share of the model's window a chat may fill before that
        compaction_min_headroom_tokens: The least room kept free in the window
        compaction_max_headroom_fraction: The most room kept free, as a share of the window
        compaction_warning_margin_tokens: How early you are told that condensing is near
        compaction_keep_recent_tokens: How much recent conversation is kept word for word
        compaction_keep_recent_turns: How many recent turns are kept word for word
        compaction_max_retries: Tries at condensing before it is given up
        compaction_target_ratios: How much each strength keeps, as a share
        compaction_ratio_tolerance: How far over that a result may land before another try
        compaction_strategy: Condense from the last summary, or from the whole chat again
        compaction_pipeline_backstop_tokens: How close to the window a research pass may get
        pin_max_trigger_fraction: The share of a chat that pinned text may take
        summary_target_chars: How long a whole-chat summary may be
        max_injected_refs: How many other chats one chat may reference
        max_todo_items: How many items a checklist may hold
        compactor_agent: The agent that writes the summaries
    """),
    **_rows("Agents", EVERYDAY, """
        agent_cycle: The agents that shift+tab steps through, in order
    """),
    **_rows("Agents", ADVANCED, """
        subagent_max_depth: How deep one agent may start another
        subagent_max_parallel: How many subagents and reads may run at once
        max_catalog_text_chars: The longest name or description of an agent or skill
    """),
    **_rows("Connections", ADVANCED, """
        mcp_max_event_bytes: The largest single answer from an MCP server over http
        shutdown_wait_s: How long closing waits for servers and shells to stop
        hf_oauth_client_id: The app that signs you in to Hugging Face
    """),
    **_rows("Display", ADVANCED, """
        theme: The colors of the terminal app
        animations: Animate the raven and the transitions
        show_thinking: Show the model's thinking as it arrives
        todo_position: Where the checklist is shown
    """),
}


def names(group: str, level: str = "") -> list[str]:
    """The settings of *group*, in order; one level only when *level* says."""
    return [name for name, setting in SETTINGS.items()
            if setting.group == group and (not level or setting.level == level)]
