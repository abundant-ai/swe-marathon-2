#!/usr/bin/env python3
"""Generate the private 16-family high-coverage case manifest at tests/data/cases/cases.json."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests" / "data" / "cases" / "cases.json"


def build_cases() -> list[dict[str, Any]]:
    """Construct the expanded 16-family high-coverage scenario suite for OpenCode 2.6.6."""
    cases: list[dict[str, Any]] = []

    def add(case: dict[str, Any]) -> None:
        cases.append(case)

    # =========================================================================
    # Family 1: cli_help_flags_errors (35 cases)
    # =========================================================================
    add({"id": "cli_version", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--version"], "no_config": True})
    add({"id": "cli_help_root", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--help"], "no_config": True})
    for sub in (
        "run", "serve", "acp", "api", "auth", "debug", "mcp", "models",
        "plugin", "reload", "session", "service", "stats", "mini",
        "machine", "pair", "upgrade", "uninstall",
    ):
        add({"id": f"cli_help_{sub}", "family": "cli_help_flags_errors", "kind": "cli", "args": [sub, "--help"], "no_config": True})
    for shell in ("bash", "zsh", "fish", "sh"):
        add({"id": f"cli_completions_{shell}", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--completions", shell], "no_config": True})
    add({"id": "cli_invalid_flag", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--no-such-flag-xyz"], "no_config": True, "check_stdout": True, "check_stderr": True})
    add({"id": "cli_invalid_subcommand", "family": "cli_help_flags_errors", "kind": "cli", "args": ["not-a-real-cmd"], "no_config": True, "check_stdout": True, "check_stderr": True})
    add({"id": "cli_debug_paths", "family": "cli_help_flags_errors", "kind": "cli", "args": ["debug", "paths"], "no_config": True})
    add({"id": "cli_debug_agents", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "debug", "agents"]})
    add({"id": "cli_debug_config", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "debug", "config"], "stdout_contains": ["opencode.json"]})
    add({"id": "cli_models_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "models"], "llm_script": {}, "check_stdout": False, "check_stderr": True, "stdout_contains": ["mock/mock-1", "mock/mock-fast"]})
    add({"id": "cli_stats_empty", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "stats"]})
    add({"id": "cli_session_list_empty", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "session", "list"]})
    add({"id": "cli_mcp_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "mcp", "list"]})
    add({"id": "cli_plugin_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "plugin", "list"]})
    add({"id": "cli_auth_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "auth", "list"]})
    add({"id": "cli_service_status", "family": "cli_help_flags_errors", "kind": "cli", "args": ["service", "status"], "no_config": True})
    add({
        "id": "cli_service_lifecycle_and_reload",
        "family": "cli_help_flags_errors",
        "kind": "service_lifecycle",
        "llm_script": {
            "title_text": "Service Run",
            "prompt_rules": [{"contains": "SVC_PING_77", "response": {"text": "SVC_PONG_77"}}],
            "final_text": "SVC_FALLBACK",
        },
    })
    add({
        "id": "cli_auth_local_account_lifecycle",
        "family": "cli_help_flags_errors",
        "kind": "server_api",
        "steps": [
            {"name": "seed_a", "method": "POST", "path": "/api/credential", "body": {"integrationID": "openai", "label": "acct-alpha", "value": {"type": "key", "key": "sk-dummy-alpha-111"}}},
            {"name": "seed_b", "method": "POST", "path": "/api/credential", "body": {"integrationID": "openai", "label": "acct-beta", "value": {"type": "key", "key": "sk-dummy-beta-222"}}},
            {"name": "cli_list", "action": "cli_api", "args": ["auth", "list", "--format", "json"], "check_json_valid": True, "check_stdout_contains": ["acct-alpha", "acct-beta", "openai"], "check_auth_list_records": [{"provider": "openai", "labels": ["acct-alpha", "acct-beta"]}]},
            {"name": "cli_export", "action": "cli_api", "args": ["auth", "export", "openai"], "save_stdout": "AUTH_EXPORT_JSON", "check_stdout_contains": ["acct-alpha", "acct-beta", "sk-dummy-alpha-111", "sk-dummy-beta-222"]},
            {"name": "cli_switch", "action": "cli_api", "args": ["auth", "switch", "openai", "acct-alpha"]},
            {
                "name": "api_after_switch",
                "method": "GET",
                "path": "/api/credential",
                "check_contains": ["acct-alpha", "acct-beta"],
                "check_records": [
                    {"match": {"integrationID": "openai", "label": "acct-alpha", "active": True, "value.key": "sk-dummy-alpha-111"}, "nonempty": ["id"]},
                    {"match": {"integrationID": "openai", "label": "acct-beta", "active": False, "value.key": "sk-dummy-beta-222"}, "nonempty": ["id"]},
                ],
            },
            {"name": "cli_export_after_switch", "action": "cli_api", "args": ["auth", "export", "openai"], "check_auth_export_active": {"acct-alpha": {"active": True, "key": "sk-dummy-alpha-111"}, "acct-beta": {"active": False, "key": "sk-dummy-beta-222"}}},
            {"name": "cli_logout", "action": "cli_api", "args": ["auth", "logout", "openai", "acct-beta"]},
            {
                "name": "api_after_logout",
                "method": "GET",
                "path": "/api/credential",
                "check_contains": ["acct-alpha"],
                "check_not_contains": ["acct-beta", "sk-dummy-beta-222"],
                "check_records": [
                    {"match": {"integrationID": "openai", "label": "acct-alpha", "active": True, "value.key": "sk-dummy-alpha-111"}, "nonempty": ["id"]},
                ],
            },
            {"name": "cli_import", "action": "cli_api", "args": ["auth", "import"], "stdin_var": "AUTH_EXPORT_JSON"},
            {
                "name": "api_after_import",
                "method": "GET",
                "path": "/api/credential",
                "check_contains": ["acct-alpha", "acct-beta", "sk-dummy-beta-222"],
                "check_records": [
                    {"match": {"integrationID": "openai", "label": "acct-alpha", "active": True, "value.key": "sk-dummy-alpha-111"}, "nonempty": ["id"]},
                    {"match": {"integrationID": "openai", "label": "acct-beta", "active": False, "value.key": "sk-dummy-beta-222"}, "nonempty": ["id"]},
                ],
            },
            {"name": "cli_import_bad", "action": "cli_api", "args": ["auth", "import"], "stdin_text": "{not-valid-json", "check_stderr_contains": ["JSON"]},
        ],
    })

    # =========================================================================
    # Family 2: config_discovery_agents (6 cases)
    # =========================================================================
    add({
        "id": "cfg_jsonc_and_layering",
        "family": "config_discovery_agents",
        "kind": "server_api",
        "config_filename": "opencode.jsonc",
        "global_config": {
            "username": "global-user",
            "share": "disabled",
            "update": False,
            "commands": {
                "globalcmd": {"description": "Global cmd", "template": "Global hello"},
            },
        },
        "raw_config_text": (
            '{\n'
            '  // JSONC comment\n'
            '  "username": "project-user",\n'
            '  "update": false,\n'
            '  "commands": {\n'
            '    "greet": {"description": "Say hi", "template": "Say hello to world"},\n'
            '  },\n'
            '}\n'
        ),
        "steps": [
            {"name": "init_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Layer Bootstrap"}},
            {"name": "init_agent", "method": "GET", "path": "/api/agent?directory=${DIR_Q}", "check_paths": ["location.directory"], "check_contains": ["location", "data"]},
            {"name": "wait_cmds", "action": "wait_http_contains", "path": "/api/command?directory=${DIR_Q}", "contains": ["globalcmd", "greet"], "timeout": 5.0},
            {
                "name": "config_get",
                "method": "GET",
                "path": "/api/config?directory=${DIR_Q}",
                "check_config_layers": [
                    {
                        "type": "document",
                        "path_suffix": "/.config/opencode/opencode.json",
                        "info_has": {"share": "disabled", "username": "global-user"},
                        "info_keys": ["commands.globalcmd"],
                    },
                    {
                        "type": "document",
                        "path_suffix": "/WORK/opencode.jsonc",
                        "info_has": {"username": "project-user"},
                        "info_keys": ["commands.greet"],
                    },
                ],
            },
            {"name": "config_shells", "method": "GET", "path": "/api/config/shell?directory=${DIR_Q}", "check_min_len": {"path": "", "min": 1}, "check_paths": ["0.path"]},
            {
                "name": "command_list",
                "method": "GET",
                "path": "/api/command?directory=${DIR_Q}",
                "check_min_len": {"path": "data", "min": 2},
                "check_contains": ["globalcmd", "greet"],
                "check_records": [
                    {"match": {"name": "globalcmd", "description": "Global cmd"}},
                    {"match": {"name": "greet", "description": "Say hi"}},
                ],
            },
            {"name": "flag_get", "method": "GET", "path": "/api/experimental/flag?directory=${DIR_Q}", "check_paths": ["location.directory", "data.full_codemode"]},
            {"name": "form_list", "method": "GET", "path": "/api/form?directory=${DIR_Q}", "check_paths": ["data"]},
            {"name": "ref_list", "method": "GET", "path": "/api/reference?directory=${DIR_Q}", "check_paths": ["location.directory", "data"]},
            {"name": "mig_v1", "method": "GET", "path": "/api/experimental/migration/v1?directory=${DIR_Q}", "check_body": True},
            {"name": "usage_lim", "method": "GET", "path": "/api/experimental/usage/limits?directory=${DIR_Q}", "check_body": True},
            {"name": "websearch_prov", "method": "GET", "path": "/api/websearch/provider?directory=${DIR_Q}", "check_paths": ["location.directory", "data"]},
            {"name": "integrations", "method": "GET", "path": "/api/integration?directory=${DIR_Q}", "check_paths": ["location.directory", "data"], "check_contains": ["location", "data"]},
            {"name": "plugins_gui", "method": "GET", "path": "/api/plugin/gui?directory=${DIR_Q}", "check_paths": ["_tag", "kind"], "check_contains": ["InvalidRequestError"]},
        ],
    })
    add({
        "id": "cfg_formatter_applies_to_edited_files",
        "family": "config_discovery_agents",
        "kind": "agent_run",
        "files": {
            "app.py": "VAL = 'UNFORMATTED_1'\n",
            "note.txt": "VAL = 'UNFORMATTED_1'\n",
        },
        "config_overrides": {
            "formatter": {
                "pyfmt": {
                    "extensions": [".py"],
                    "command": [
                        "python3",
                        "-c",
                        "import pathlib,sys; p=pathlib.Path(sys.argv[1]); p.write_text(p.read_text().replace('EDITED_RAW', 'FORMATTED_BY_HOOK'))",
                        "$FILE",
                    ],
                }
            }
        },
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Edit app.py and note.txt"], "stdout_contains": ["FORMATTER_RUN_OK"]},
        ],
        "llm_script": {
            "title_text": "Formatter test",
            "steps": [
                {"tool_calls": [
                    {"id": "fmt_py", "name": "edit", "arguments": {"path": "${WORK}/app.py", "oldString": "UNFORMATTED_1", "newString": "EDITED_RAW"}},
                    {"id": "fmt_txt", "name": "edit", "arguments": {"path": "${WORK}/note.txt", "oldString": "UNFORMATTED_1", "newString": "EDITED_RAW"}},
                ]},
            ],
            "final_text": "FORMATTER_RUN_OK",
        },
        "check_files": ["app.py", "note.txt"],
    })
    add({
        "id": "cfg_custom_agents_and_skills",
        "family": "config_discovery_agents",
        "kind": "server_api",
        "files": {
            "AGENTS.md": "# Root Rules\nPrefer pure functions.\n",
            "sub/AGENTS.md": "# Sub Rules\nAlways write unit tests.\n",
            ".opencode/skills/lint-helper/SKILL.md": "---\nname: lint-helper\ndescription: Deterministic lint guide\n---\nRun ruff before finishing.\n",
            "main.py": "print('ok')\n",
        },
        "config_overrides": {
            "agents": {
                "auditor": {
                    "description": "Read-only code auditor",
                    "mode": "subagent",
                    "system": "Inspect code without editing.",
                }
            }
        },
        "llm_script": {"title_text": "Discovery Init", "final_text": "DISCOVERY_READY"},
        "steps": [
            {"name": "init_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Discovery Bootstrap"}, "save": {"sid": "data.id"}},
            {"name": "init_prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Bootstrap discovery", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "init_wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "agents",
                "method": "GET",
                "path": "/api/agent?directory=${DIR_Q}",
                "check_contains": ["build", "plan", "auditor"],
                "check_records": [
                    {"match": {"id": "build", "mode": "primary"}, "nonempty": ["name", "description"]},
                    {"match": {"id": "plan", "mode": "primary"}, "nonempty": ["name", "description"]},
                    {"match": {"id": "auditor", "mode": "subagent"}, "contains": {"description": "Read-only code auditor", "system": "Inspect code without editing."}},
                ],
            },
            {
                "name": "skills",
                "method": "GET",
                "path": "/api/skill?directory=${DIR_Q}",
                "check_contains": ["lint-helper"],
                "check_records": [
                    {"match": {"name": "lint-helper"}, "contains": {"description": "Deterministic lint guide", "content": "Run ruff before finishing."}},
                ],
            },
            {
                "name": "providers",
                "method": "GET",
                "path": "/api/provider?directory=${DIR_Q}",
                "check_min_len": {"path": "data", "min": 1},
                "check_contains": ["mock"],
                "check_records": [
                    {"match": {"id": "mock"}, "nonempty": ["name"]},
                ],
            },
            {
                "name": "models",
                "method": "GET",
                "path": "/api/model?directory=${DIR_Q}",
                "check_min_len": {"path": "data", "min": 1},
                "check_contains": ["mock-1"],
                "check_records": [
                    {"match": {"id": "mock-1", "providerID": "mock", "enabled": True}, "nonempty": ["name"]},
                    {"match": {"id": "mock-fast", "providerID": "mock", "enabled": True}, "nonempty": ["name"]},
                ],
            },
            {"name": "model_default", "method": "GET", "path": "/api/model/default?directory=${DIR_Q}", "check_paths": ["data.id", "data.providerID"], "check_contains": ["mock-1"]},
        ],
    })
    add({
        "id": "cfg_agents_md_injected_to_llm",
        "family": "config_discovery_agents",
        "kind": "agent_run",
        "files": {
            "AGENTS.md": "# Custom Rule\nUNIQUE_INSTRUCTION_TOKEN_8842\n",
            "hello.txt": "hi\n",
        },
        "invocations": [{"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Check repo rules"], "stdout_contains": ["SAW_AGENTS_MD_OK"]}],
        "llm_script": {
            "title_text": "Rules check",
            "prompt_rules": [{"contains": "UNIQUE_INSTRUCTION_TOKEN_8842", "response": {"text": "SAW_AGENTS_MD_OK"}}],
            "final_text": "MISSED_AGENTS_MD",
        },
    })
    add({
        "id": "cfg_patch_and_location_reload",
        "family": "config_discovery_agents",
        "kind": "server_api",
        "config_overrides": {"instructions": ["initial-rule-91.md"]},
        "steps": [
            {
                "name": "loc_get",
                "method": "GET",
                "path": "/api/location?location[directory]=${DIR_Q}",
                "check_paths": ["directory", "project.directory", "project.canonical"],
            },
            {
                "name": "dbg_loc_list",
                "method": "GET",
                "path": "/api/debug/location",
                "check_paths": ["0.directory"],
            },
            {
                "name": "cfg_before",
                "method": "GET",
                "path": "/api/config?location[directory]=${DIR_Q}",
                "check_contains": ["initial-rule-91.md"],
                "check_not_contains": ["reloaded-rule-92.md", "qa_reloaded_92", "mcp_apps"],
                "check_config_layers": [
                    {"type": "document", "path_suffix": "/opencode.json", "info_has": {"instructions": ["initial-rule-91.md"]}},
                ],
            },
            {
                "name": "cfg_patch",
                "method": "PATCH",
                "path": "/api/experimental/config",
                "body": {"shell": "/bin/sh", "experimental": {"mcp_apps": True}},
            },
            {
                "name": "cfg_after_patch",
                "method": "GET",
                "path": "/api/config?location[directory]=${DIR_Q}",
                "check_contains": ["\"shell\"", "/bin/sh", "mcp_apps"],
                "check_config_layers": [
                    {"type": "document", "info_has": {"shell": "/bin/sh", "experimental.mcp_apps": True}},
                    {"type": "document", "path_suffix": "/opencode.json", "info_has": {"instructions": ["initial-rule-91.md"]}},
                ],
            },
            {
                "name": "edit_proj_cfg",
                "action": "touch_file",
                "file": "opencode.json",
                "content": json.dumps({"instructions": ["reloaded-rule-92.md"], "username": "qa_reloaded_92"}, indent=2) + "\n",
            },
            {
                "name": "loc_reload",
                "method": "POST",
                "path": "/api/location/reload",
                "body": {},
            },
            {
                "name": "cfg_after_reload",
                "method": "GET",
                "path": "/api/config?location[directory]=${DIR_Q}",
                "check_contains": ["reloaded-rule-92.md", "qa_reloaded_92", "/bin/sh"],
                "check_not_contains": ["initial-rule-91.md"],
                "check_config_layers": [
                    {"type": "document", "info_has": {"shell": "/bin/sh", "experimental.mcp_apps": True}},
                    {"type": "document", "path_suffix": "/opencode.json", "info_has": {"username": "qa_reloaded_92", "instructions": ["reloaded-rule-92.md"]}},
                ],
            },
        ],
    })
    add({
        "id": "cfg_plan_agent_run",
        "family": "config_discovery_agents",
        "kind": "agent_run",
        "files": {"spec.md": "# Architecture\nKeep it modular.\n"},
        "invocations": [
            {
                "args": ["run", "--standalone", "--auto", "--agent", "plan", "--model", "mock/mock-1", "Plan changes"],
                "stdout_contains": ["PLAN_COMPLETE"],
                "check_files_after": ["outside_plan.txt"],
            },
            {
                "args": ["run", "--standalone", "--auto", "--agent", "build", "--model", "mock/mock-1", "Plan changes"],
                "stdout_contains": ["PLAN_COMPLETE"],
                "check_files_after": ["outside_plan.txt"],
            },
        ],
        "llm_script": {
            "title_text": "Plan mode",
            "steps": [
                {"tool_calls": [{"id": "plan_r", "name": "read", "arguments": {"path": "${WORK}/spec.md"}}]},
                {"tool_calls": [{"id": "plan_w", "name": "write", "arguments": {"path": "${WORK}/outside_plan.txt", "content": "BUILD_WRITE_OK\n"}}]},
            ],
            "final_text": "PLAN_COMPLETE",
        },
    })
    add({
        "id": "cfg_custom_primary_agent_run",
        "family": "config_discovery_agents",
        "kind": "agent_run",
        "files": {"hello.txt": "hi\n"},
        "config_overrides": {
            "agents": {
                "reviewer": {
                    "mode": "primary",
                    "description": "Strict code reviewer",
                    "system": "CUSTOM_PRIMARY_REVIEWER_RULE_771",
                }
            }
        },
        "invocations": [
            {
                "args": ["run", "--standalone", "--auto", "--agent", "reviewer", "--model", "mock/mock-1", "Review hello.txt"],
                "stdout_contains": ["SAW_CUSTOM_PRIMARY_OK"],
            },
            {
                "args": ["run", "--standalone", "--auto", "--agent", "build", "--model", "mock/mock-1", "Review hello.txt"],
                "stdout_contains": ["BUILD_CONTROL_OK"],
                "stdout_not_contains": ["SAW_CUSTOM_PRIMARY_OK"],
            },
        ],
        "llm_script": {
            "title_text": "Custom primary",
            "prompt_rules": [{"contains": "CUSTOM_PRIMARY_REVIEWER_RULE_771", "response": {"text": "SAW_CUSTOM_PRIMARY_OK"}}],
            "final_text": "BUILD_CONTROL_OK",
        },
    })
    add({
        "id": "cfg_nested_and_sibling_directories",
        "family": "config_discovery_agents",
        "kind": "server_api",
        "files": {
            "sub/opencode.json": json.dumps({"username": "sub-user", "commands": {"subcmd": {"description": "Sub cmd", "template": "Sub"}, "sharedcmd": {"description": "Shared sub", "template": "from-sub"}}}, indent=2) + "\n",
            "sib/opencode.json": json.dumps({"username": "sib-user", "commands": {"sibcmd": {"description": "Sib cmd", "template": "Sib"}}}, indent=2) + "\n",
        },
        "config_overrides": {
            "username": "root-user",
            "commands": {
                "rootcmd": {"description": "Root cmd", "template": "Root"},
                "sharedcmd": {"description": "Shared root", "template": "from-root"},
            },
        },
        "steps": [
            {
                "name": "root_cfg",
                "method": "GET",
                "path": "/api/config?location[directory]=${DIR_Q}",
                "check_config_layers": [{"type": "document", "path_suffix": "/WORK/opencode.json", "info_has": {"username": "root-user"}, "info_keys": ["commands.rootcmd"]}],
                "check_not_contains": ["sub-user", "sib-user"],
            },
            {
                "name": "sub_cfg",
                "method": "GET",
                "path": "/api/config?location[directory]=${SUB_DIR_Q}",
                "check_config_layers": [
                    {"type": "document", "path_suffix": "/WORK/opencode.json", "info_has": {"username": "root-user"}, "info_keys": ["commands.rootcmd"]},
                    {"type": "document", "path_suffix": "/WORK/sub/opencode.json", "info_has": {"username": "sub-user"}, "info_keys": ["commands.subcmd", "commands.sharedcmd"]},
                ],
                "check_not_contains": ["sib-user"],
            },
            {
                "name": "sib_cfg",
                "method": "GET",
                "path": "/api/config?location[directory]=${SIB_DIR_Q}",
                "check_config_layers": [
                    {"type": "document", "path_suffix": "/WORK/opencode.json", "info_has": {"username": "root-user"}, "info_keys": ["commands.rootcmd"]},
                    {"type": "document", "path_suffix": "/WORK/sib/opencode.json", "info_has": {"username": "sib-user"}, "info_keys": ["commands.sibcmd"]},
                ],
                "check_not_contains": ["sub-user"],
            },
            {
                "name": "sub_cli_dbg",
                "action": "cli_api",
                "no_server_flag": True,
                "cwd_subdir": "sub",
                "args": ["--standalone", "debug", "config"],
                "check_stdout_contains": ["root-user", "sub-user", "subcmd"],
                "check_stdout_not_contains": ["sib-user"],
            },
            {
                "name": "edit_sub_cfg",
                "action": "touch_file",
                "file": "sub/opencode.json",
                "content": json.dumps({"username": "sub-reloaded-99", "commands": {"subcmd2": {"description": "Sub2", "template": "Sub2"}}}, indent=2) + "\n",
            },
            {"name": "reload_sub", "method": "POST", "path": "/api/location/reload?location[directory]=${SUB_DIR_Q}", "body": {}},
            {
                "name": "sub_cfg_after",
                "method": "GET",
                "path": "/api/config?location[directory]=${SUB_DIR_Q}",
                "check_config_layers": [
                    {"type": "document", "path_suffix": "/WORK/opencode.json", "info_has": {"username": "root-user"}},
                    {"type": "document", "path_suffix": "/WORK/sub/opencode.json", "info_has": {"username": "sub-reloaded-99"}, "info_keys": ["commands.subcmd2"]},
                ],
                "check_not_contains": ["sub-user", "sib-user"],
            },
            {
                "name": "sib_cfg_unchanged",
                "method": "GET",
                "path": "/api/config?location[directory]=${SIB_DIR_Q}",
                "check_config_layers": [
                    {"type": "document", "path_suffix": "/WORK/opencode.json", "info_has": {"username": "root-user"}},
                    {"type": "document", "path_suffix": "/WORK/sib/opencode.json", "info_has": {"username": "sib-user"}, "info_keys": ["commands.sibcmd"]},
                ],
                "check_not_contains": ["sub-reloaded-99", "subcmd2"],
            },
        ],
    })

    # =========================================================================
    # Family 3: agent_loop_streaming (9 cases — all 4 protocols + errors + file attach + generate/text)
    # =========================================================================
    add({
        "id": "loop_openai_compat_streaming_json",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"calc.py": "def sub(a, b):\n    return a + b\n"},
        "invocations": [
            {
                "args": ["run", "--standalone", "--auto", "--format", "json", "--thinking", "--title", "Fix Sub", "--model", "mock/mock-1", "Fix calc.py"],
                "parse_json_events": True,
                "json_event_contains": ["FIXED_SUB_OK", "calc.py"],
            },
        ],
        "llm_script": {
            "title_text": "Fix Sub",
            "steps": [
                {"reasoning": "Inspecting calc.py first.", "tool_calls": [{"id": "c1", "name": "read", "arguments": {"path": "${WORK}/calc.py"}}]},
                {"tool_calls": [{"id": "c2", "name": "edit", "arguments": {"path": "${WORK}/calc.py", "oldString": "return a + b", "newString": "return a - b"}}]},
            ],
            "final_text": "FIXED_SUB_OK",
        },
        "check_openai_chat_contract": {
            "model": "mock-1",
            "prompt": "Fix calc.py",
            "min_turns": 3,
            "tools": ["read", "edit"],
            "tool_args": {
                "read": {"path": "string"},
                "edit": {"path": "string", "oldString": "string", "newString": "string"},
            },
            "tool_ids": ["c1", "c2"],
            "tool_call_names": {"c1": "read", "c2": "edit"},
        },
        "check_files": ["calc.py"],
    })
    add({
        "id": "loop_parallel_tool_execution",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "invocations": [
            {
                "args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Run parallel rendezvous"],
                "stdout_contains": ["PARALLEL_TOOLS_OK"],
            },
        ],
        "llm_script": {
            "title_text": "Parallel tools",
            "steps": [
                {
                    "tool_calls": [
                        {
                            "id": "par_a",
                            "name": "shell",
                            "arguments": {
                                "command": (
                                    "python3 -c \"import pathlib,time; pathlib.Path('par_a.ready').write_text('1'); "
                                    "end=time.time()+3.0; ok=False\n"
                                    "while time.time()<end:\n"
                                    " if pathlib.Path('par_b.ready').exists(): ok=True; break\n"
                                    " time.sleep(0.02)\n"
                                    "print('PAR_A:' + ('PAIRED' if ok else 'SOLO'))\""
                                )
                            },
                        },
                        {
                            "id": "par_b",
                            "name": "shell",
                            "arguments": {
                                "command": (
                                    "python3 -c \"import pathlib,time; pathlib.Path('par_b.ready').write_text('1'); "
                                    "end=time.time()+3.0; ok=False\n"
                                    "while time.time()<end:\n"
                                    " if pathlib.Path('par_a.ready').exists(): ok=True; break\n"
                                    " time.sleep(0.02)\n"
                                    "print('PAR_B:' + ('PAIRED' if ok else 'SOLO'))\""
                                )
                            },
                        },
                    ]
                }
            ],
            "final_text": "PARALLEL_TOOLS_OK",
        },
    })
    add({
        "id": "loop_anthropic_protocol",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "provider_protocol": "anthropic",
        "check_anthropic_prompt": "Read and update a.txt",
        "files": {"a.txt": "alpha\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock-anth/claude-mock-1", "Read and update a.txt"], "stdout_contains": ["ANTH_DONE"]},
        ],
        "llm_script": {
            "title_text": "Anthropic run",
            "steps": [
                {"tool_calls": [{"id": "toolu_1", "name": "read", "arguments": {"path": "${WORK}/a.txt"}}]},
                {"tool_calls": [{"id": "toolu_2", "name": "write", "arguments": {"path": "${WORK}/b.txt", "content": "beta\n"}}]},
            ],
            "final_text": "ANTH_DONE",
        },
        "check_files": ["b.txt"],
    })
    add({
        "id": "loop_anthropic_retry_429",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "provider_protocol": "anthropic",
        "check_anthropic_prompt": "Handle 429 retry",
        "files": {"x.txt": "hello\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock-anth/claude-mock-1", "Handle 429 retry"], "stdout_contains": ["ANTH_RETRY_OK"]},
        ],
        "llm_script": {"title_text": "Anth retry", "fail_first_status": 429, "fail_first_count": 1, "final_text": "ANTH_RETRY_OK"},
    })
    add({
        "id": "loop_openai_responses_protocol",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "provider_protocol": "openai-responses",
        "check_responses_prompt": "Patch r.txt",
        "check_responses_model": "gpt-mock-1",
        "check_responses_tools": ["read", "patch"],
        "check_responses_min_turns": 3,
        "files": {"r.txt": "resp\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock-oai/gpt-mock-1", "Patch r.txt and add out.txt"], "stdout_contains": ["OAI_RESP_DONE"]},
        ],
        "llm_script": {
            "title_text": "OpenAI Responses run",
            "steps": [
                {"tool_calls": [{"id": "call_resp_1", "name": "read", "arguments": {"path": "${WORK}/r.txt"}}]},
                {"tool_calls": [{"id": "call_resp_2", "name": "patch", "arguments": {"patchText": "*** Begin Patch\n*** Add File: out.txt\n+responses-ok\n*** Update File: r.txt\n@@\n-resp\n+resp-patched\n*** End Patch"}}]},
            ],
            "final_text": "OAI_RESP_DONE",
        },
        "check_files": ["r.txt", "out.txt"],
    })
    add({
        "id": "loop_google_gemini_protocol",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "provider_protocol": "google",
        "check_gemini_prompt": "Say hello",
        "files": {"g.txt": "gem\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock-goog/gemini-mock-1", "Say hello"], "stdout_contains": ["GEMINI_DONE"], "check_default_streams": True},
        ],
        "llm_script": {"title_text": "Gemini run", "final_text": "GEMINI_DONE"},
    })
    add({
        "id": "loop_retry_429_and_malformed_tool",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"m.txt": "hello\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Test retry and bad tool args"], "stdout_contains": ["RECOVERED_OK"], "check_default_streams": True},
        ],
        "llm_script": {
            "title_text": "Retry test",
            "fail_first_status": 429,
            "fail_first_count": 1,
            "steps": [
                {"tool_calls": [{"id": "bad_1", "name": "read", "arguments": {"wrongKey": 123}}]},
                {"tool_calls": [{"id": "ok_2", "name": "read", "arguments": {"path": "${WORK}/m.txt"}}]},
            ],
            "final_text": "RECOVERED_OK",
        },
    })
    add({
        "id": "loop_file_attachment_and_stats",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"attached.txt": "ATTACH_TOKEN_5512\n", "extra.txt": "EXTRA_STATS_FILE\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--file", "${WORK}/attached.txt", "--model", "mock/mock-1", "Inspect attached file"], "stdout_contains": ["ATTACHED_SEEN_OK"]},
            {"args": ["run", "--standalone", "--auto", "--continue", "--model", "mock/mock-1", "SECOND_STATS_TURN"], "stdout_contains": ["SECOND_STATS_OK"]},
            {"args": ["stats", "--standalone"], "check_stats_populated": {"contains": ["1 session", "2 prompts", "3 steps", "435 tokens", "tool success"]}},
        ],
        "check_llm_request_contains": ["ATTACH_TOKEN_5512", "EXTRA_STATS_FILE"],
        "llm_script": {
            "title_text": "Attach test",
            "prompt_rules": [
                {"contains": "SECOND_STATS_TURN", "match_last_user": True, "response": {"text": "SECOND_STATS_OK"}},
                {
                    "contains": "ATTACH_TOKEN_5512",
                    "tool_call_id": "stats_rd_1",
                    "before_tool": {"tool_calls": [{"id": "stats_rd_1", "name": "read", "arguments": {"path": "${WORK}/extra.txt"}}]},
                    "response": {"text": "ATTACHED_SEEN_OK"},
                },
            ],
            "final_text": "MISSING_ATTACHMENT",
        },
    })
    add({
        "id": "loop_continue_and_fork_cli",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"note.txt": "v1\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "First turn HIST_TOKEN_91"], "stdout_contains": ["FIRST_OK"]},
            {"args": ["run", "--standalone", "--auto", "--continue", "--model", "mock/mock-1", "SECOND_PROMPT"], "stdout_contains": ["SECOND_OK"], "llm_req_ordered_turns": [["user", "HIST_TOKEN_91"], ["assistant", "FIRST_OK"], ["user", "SECOND_PROMPT"]]},
            {"args": ["run", "--standalone", "--auto", "--continue", "--fork", "--archived", "--model", "mock/mock-1", "FORK_PROMPT"], "stdout_contains": ["FORK_OK"], "llm_req_ordered_turns": [["user", "HIST_TOKEN_91"], ["assistant", "FIRST_OK"], ["user", "SECOND_PROMPT"], ["assistant", "SECOND_OK"], ["user", "FORK_PROMPT"]]},
            {
                "args": ["session", "--standalone", "list", "--format", "json"],
                "check_nonempty_stdout": True,
                "check_json_len": 2,
                "check_distinct_session_ids": True,
                "check_fork_exports": {
                    "inherited": ["HIST_TOKEN_91", "SECOND_PROMPT"],
                    "fork_only": "FORK_PROMPT",
                    "inherited_turns": [
                        ["user", "HIST_TOKEN_91"],
                        ["assistant", "FIRST_OK"],
                        ["user", "SECOND_PROMPT"],
                        ["assistant", "SECOND_OK"],
                    ],
                    "fork_only_turns": [
                        ["user", "FORK_PROMPT"],
                        ["assistant", "FORK_OK"],
                    ],
                },
            },
        ],
        "llm_script": {
            "title_text": "Continue test",
            "prompt_rules": [
                {"contains": "FORK_PROMPT", "match_last_user": True, "response": {"text": "FORK_OK"}},
                {"contains": "SECOND_PROMPT", "match_last_user": True, "response": {"text": "SECOND_OK"}},
            ],
            "final_text": "FIRST_OK",
        },
    })
    add({
        "id": "cli_session_target_and_export_import",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--title", "First Target Session", "--model", "mock/mock-1", "FIRST_SESSION_TOKEN_11"], "stdout_contains": ["FIRST_TARGET_OK"]},
            {"args": ["run", "--standalone", "--auto", "--title", "Second Newer Session", "--model", "mock/mock-1", "SECOND_SESSION_TOKEN_22"], "stdout_contains": ["SECOND_TARGET_OK"]},
            {"args": ["session", "--standalone", "list", "--format", "json"], "check_json_len": 2, "save_json_path": {"newer_sid": "0.id", "older_sid": "1.id"}},
            {"args": ["session", "--standalone", "export", "${older_sid}"], "save_stdout_to_file": "cli_exported.json", "stdout_contains": ["FIRST_SESSION_TOKEN_11", "FIRST_TARGET_OK"], "export_ordered_turns": [["user", "FIRST_SESSION_TOKEN_11"], ["assistant", "FIRST_TARGET_OK"]]},
            {"args": ["session", "--standalone", "delete", "${older_sid}"], "stdout_contains": ["${older_sid}"]},
            {"args": ["session", "--standalone", "list", "--format", "json"], "check_json_len": 1, "check_session_ids_contain": ["${newer_sid}"], "check_session_ids_absent": ["${older_sid}"], "stdout_contains": ["${newer_sid}"], "stdout_not_contains": ["${older_sid}"]},
            {"args": ["session", "--standalone", "import", "${EXPORT_FILE}"], "stdout_contains": ["${older_sid}"]},
            {"args": ["session", "--standalone", "list", "--format", "json"], "check_json_len": 2, "check_session_ids_contain": ["${older_sid}", "${newer_sid}"], "stdout_contains": ["${older_sid}", "${newer_sid}"]},
            {"args": ["run", "--standalone", "--auto", "--session", "${older_sid}", "--model", "mock/mock-1", "ADVANCE_OLDER_33"], "stdout_contains": ["OLDER_ADVANCED_OK"], "llm_req_ordered_turns": [["user", "FIRST_SESSION_TOKEN_11"], ["assistant", "FIRST_TARGET_OK"], ["user", "ADVANCE_OLDER_33"]]},
            {"args": ["session", "--standalone", "export", "${newer_sid}"], "stdout_contains": ["SECOND_SESSION_TOKEN_22"], "stdout_not_contains": ["ADVANCE_OLDER_33"], "export_ordered_turns": [["user", "SECOND_SESSION_TOKEN_22"], ["assistant", "SECOND_TARGET_OK"]]},
        ],
        "llm_script": {
            "title_text": "Session CLI",
            "prompt_rules": [
                {"contains": "ADVANCE_OLDER_33", "match_last_user": True, "response": {"text": "OLDER_ADVANCED_OK"}},
                {"contains": "SECOND_SESSION_TOKEN_22", "match_last_user": True, "response": {"text": "SECOND_TARGET_OK"}},
                {"contains": "FIRST_SESSION_TOKEN_11", "match_last_user": True, "response": {"text": "FIRST_TARGET_OK"}},
            ],
            "final_text": "CLI_SES_FALLBACK",
        },
    })
    add({
        "id": "loop_generate_text_api",
        "family": "agent_loop_streaming",
        "kind": "server_api",
        "llm_script": {"ignore_no_tools": True, "final_text": "GEN_TEXT_API_OK"},
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Generate Context"}, "save": {"sid": "data.id"}},
            {"name": "gen_text", "method": "POST", "path": "/api/session/${sid}/generate?directory=${DIR_Q}", "body": {"prompt": "Generate summary"}, "check_paths": ["data.text"], "check_contains": ["GEN_TEXT_API_OK"]},
        ],
    })

    # =========================================================================
    # Family 4: tools_filesystem_search (4 cases)
    # =========================================================================
    add({
        "id": "tools_read_write_edit_edges",
        "family": "tools_filesystem_search",
        "kind": "agent_run",
        "files": {
            "lines.txt": "L1\nL2\nL3\nL4\nL5\n",
            "dup.txt": "foo = 1\nfoo = 2\nfoo = 3\n",
            "big.txt": "".join(f"ROW_{i:04d}_DATA_PAYLOAD_0123456789\n" for i in range(1, 2501)),
        },
        "check_tool_lengths": True,
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Exercise read write edit"], "stdout_contains": ["FS_TOOLS_OK"], "check_default_streams": True, "canonicalize_parallel_stderr": True},
        ],
        "llm_script": {
            "title_text": "FS tools",
            "steps": [
                {"tool_calls": [
                    {"id": "r_slice", "name": "read", "arguments": {"path": "${WORK}/lines.txt", "offset": 2, "limit": 2}},
                    {"id": "r_big", "name": "read", "arguments": {"path": "${WORK}/big.txt"}},
                    {"id": "r_miss", "name": "read", "arguments": {"path": "${WORK}/nope.txt"}},
                    {"id": "r_dir", "name": "read", "arguments": {"path": "${WORK}"}},
                ]},
                {"tool_calls": [
                    {"id": "w_nested", "name": "write", "arguments": {"path": "${WORK}/deep/dir/created.txt", "content": "nested-val\n"}},
                    {"id": "w_over", "name": "write", "arguments": {"path": "${WORK}/lines.txt", "content": "OVERWRITTEN\n"}},
                    {"id": "e_ambig", "name": "edit", "arguments": {"path": "${WORK}/dup.txt", "oldString": "foo", "newString": "bar"}},
                    {"id": "e_all", "name": "edit", "arguments": {"path": "${WORK}/dup.txt", "oldString": "foo", "newString": "baz", "replaceAll": True}},
                    {"id": "e_miss", "name": "edit", "arguments": {"path": "${WORK}/lines.txt", "oldString": "NOT_THERE", "newString": "X"}},
                ]},
            ],
            "final_text": "FS_TOOLS_OK",
        },
        "check_files": ["deep/dir/created.txt", "dup.txt", "lines.txt"],
    })
    add({
        "id": "tools_glob_and_grep_sweep",
        "family": "tools_filesystem_search",
        "kind": "agent_run",
        "canonicalize_search_order": True,
        "files": {
            "src/a.py": "def target_alpha():\n    return 101\n",
            "src/b.ts": "export const TARGET_ALPHA = 202;\n",
            "src/literal.txt": "price is $10.00 [exact]\n",
            ".hidden_file.txt": "secret_needle\n",
        },
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Search repo"], "stdout_contains": ["SEARCH_OK"]},
        ],
        "llm_script": {
            "title_text": "Search tools",
            "steps": [
                {"tool_calls": [
                    {"id": "g_py", "name": "glob", "arguments": {"pattern": "**/*.py", "path": "${WORK}"}},
                    {"id": "g_hid", "name": "glob", "arguments": {"pattern": "*.txt", "path": "${WORK}", "hidden": True, "limit": 5}},
                    {"id": "gr_ci", "name": "grep", "arguments": {"pattern": "target_alpha", "path": "${WORK}", "caseSensitive": False}},
                    {"id": "gr_inc", "name": "grep", "arguments": {"pattern": "target_alpha", "path": "${WORK}", "include": "*.py", "caseSensitive": True}},
                    {"id": "gr_lit", "name": "grep", "arguments": {"pattern": "$10.00 [exact]", "path": "${WORK}", "literal": True}},
                    {"id": "gr_none", "name": "grep", "arguments": {"pattern": "ZZZ_NEVER_MATCHES", "path": "${WORK}"}},
                ]},
            ],
            "final_text": "SEARCH_OK",
        },
    })

    # =========================================================================
    # Family 5: tools_shell_codemode_web (3 cases)
    # =========================================================================
    add({
        "id": "tools_shell_codemode_webfetch_skill_subagent",
        "family": "tools_shell_codemode_web",
        "kind": "agent_run",
        "files": {
            "sub/script.py": "print('SUB_WORKDIR_OK')\n",
            ".opencode/skills/math-guide/SKILL.md": "---\nname: math-guide\ndescription: Math skill\n---\nUse exact integers.\n",
        },
        "config_overrides": {
            "agents": {
                "helper": {"description": "Helper subagent", "mode": "subagent", "system": "Reply concisely."}
            }
        },
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Run shell codemode webfetch skill subagent"], "stdout_contains": ["EXEC_ALL_OK"]},
        ],
        "llm_script": {
            "title_text": "Exec tools",
            "prompt_rules": [{"contains": "SUBAGENT_PING_77", "response": {"text": "SUBAGENT_PONG_77"}}],
            "steps": [
                {"tool_calls": [
                    {"id": "sh_ok", "name": "shell", "arguments": {"command": "python3 script.py", "workdir": "${WORK}/sub"}},
                    {"id": "sh_nz", "name": "shell", "arguments": {"command": "echo err_out >&2; exit 4"}},
                    {"id": "cm_ok", "name": "execute", "arguments": {"code": "const xs = [1, 2, 3, 4]; return xs.reduce((a, b) => a + b, 0)"}},
                    {"id": "wf_html", "name": "webfetch", "arguments": {"url": "http://127.0.0.1:${LLM_PORT}/doc.html", "format": "markdown"}},
                    {"id": "wf_json", "name": "webfetch", "arguments": {"url": "http://127.0.0.1:${LLM_PORT}/data.json", "format": "text"}},
                    {"id": "wf_404", "name": "webfetch", "arguments": {"url": "http://127.0.0.1:${LLM_PORT}/missing.html", "format": "text"}},
                    {"id": "sk_1", "name": "skill", "arguments": {"id": "math-guide"}},
                ]},
                {"tool_calls": [
                    {"id": "sub_1", "name": "subagent", "arguments": {"agent": "helper", "description": "Ping helper", "prompt": "SUBAGENT_PING_77"}},
                ]},
            ],
            "final_text": "EXEC_ALL_OK",
        },
    })
    add({
        "id": "tools_codemode_multi_turn_and_error",
        "family": "tools_shell_codemode_web",
        "kind": "agent_run",
        "files": {"data.json": "{\"items\": [10, 20, 30]}\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Exercise codemode deeply"], "stdout_contains": ["CODEMODE_DEEP_OK"]},
        ],
        "llm_script": {
            "title_text": "CodeMode deep",
            "steps": [
                {"tool_calls": [
                    {"id": "cm_str", "name": "execute", "arguments": {"code": "console.log('CM_LOG_LINE'); const obj = {a: 10, b: [1,2,3]}; return JSON.stringify(obj)"}},
                    {"id": "cm_err", "name": "execute", "arguments": {"code": "throw new Error('intentional_cm_err')"}},
                ]},
                {"tool_calls": [
                    {"id": "cm_tool", "name": "execute", "arguments": {"code": "const res = await tools.read({ path: '${WORK}/data.json' }); return JSON.stringify(res).includes('30') ? 'CM_READ_OK' : 'CM_READ_MISS'"}},
                    {"id": "cm_async", "name": "execute", "arguments": {"code": "const p = Promise.resolve(21); return (await p) * 2"}},
                ]},
            ],
            "final_text": "CODEMODE_DEEP_OK",
        },
    })

    # =========================================================================
    # Family 6: permissions_policy (3 cases)
    # =========================================================================
    add({
        "id": "perm_deny_blocks_shell",
        "family": "permissions_policy",
        "kind": "agent_run",
        "config_overrides": {
            "permissions": [{"action": "shell", "resource": "*", "effect": "deny"}],
        },
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Try blocked shell"], "stdout_contains": ["DENY_HANDLED"]},
        ],
        "llm_script": {
            "title_text": "Deny test",
            "steps": [
                {"tool_calls": [{"id": "sh_denied", "name": "shell", "arguments": {"command": "touch should_not_exist.txt"}}]},
            ],
            "final_text": "DENY_HANDLED",
        },
        "check_files": ["should_not_exist.txt"],
    })
    add({
        "id": "perm_ask_approve_once_and_reject",
        "family": "permissions_policy",
        "kind": "server_api",
        "config_overrides": {
            "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}],
        },
        "llm_script": {
            "title_text": "Perm API",
            "prompt_rules": [
                {
                    "contains": "TRIGGER_ONCE",
                    "match_last_user": True,
                    "tool_call_id": "p_once",
                    "before_tool": {"tool_calls": [{"id": "p_once", "name": "shell", "arguments": {"command": "echo APPROVED_ONCE > once.txt && echo ONCE_STDOUT"}}]},
                    "response": {"text": "ONCE_DONE"},
                },
                {
                    "contains": "TRIGGER_REJECT",
                    "match_last_user": True,
                    "tool_call_id": "p_rej",
                    "before_tool": {"tool_calls": [{"id": "p_rej", "name": "shell", "arguments": {"command": "echo BAD > rejected.txt"}}]},
                    "response": {"text": "REJECT_DONE"},
                },
            ],
            "final_text": "DEFAULT",
        },
        "subscribe_sse": True,
        "sse_check": {
            "session_var": "sid",
            "required_event_payloads": [
                {"type": "session.created", "contains": ["Perm Test"]},
                {"type": "permission.asked", "contains": ["${sid}", "${pid1}", "shell"]},
                {"type": "permission.replied", "contains": ["${sid}", "${pid1}", "once"]},
                {"type": "permission.asked", "contains": ["${sid}", "${pid2}", "shell"]},
                {"type": "permission.replied", "contains": ["${sid}", "${pid2}", "reject"]},
            ],
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Perm Test"}, "save": {"sid": "data.id"}},
            {"name": "prompt_once", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_ONCE", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll_once", "action": "poll_permission", "session_id": "${sid}", "expect_action": "shell", "expect_resource_contains": "APPROVED_ONCE", "save_as": "pid1"},
            {"name": "get_perm", "method": "GET", "path": "/api/session/${sid}/permission/${pid1}?directory=${DIR_Q}", "check_paths": ["data.action", "data.resources"], "check_exact_paths": {"data.id": "${pid1}", "data.sessionID": "${sid}"}, "check_contains": ["${pid1}", "${sid}", "shell", "echo APPROVED_ONCE > once.txt"]},
            {"name": "reply_once", "method": "POST", "path": "/api/session/${sid}/permission/${pid1}/reply?directory=${DIR_Q}", "body": {"decision": "once"}},
            {"name": "wait1", "action": "sleep", "seconds": 1.2},
            {"name": "prompt_rej", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_REJECT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll_rej", "action": "poll_permission", "session_id": "${sid}", "expect_action": "shell", "expect_resource_contains": "rejected.txt", "save_as": "pid2"},
            {"name": "reply_rej", "method": "POST", "path": "/api/session/${sid}/permission/${pid2}/reply?directory=${DIR_Q}", "body": {"decision": "reject", "message": "not permitted"}},
            {"name": "wait2", "action": "sleep", "seconds": 1.2},
            {"name": "saved_list", "method": "GET", "path": "/api/permission/saved?directory=${DIR_Q}", "check_paths": ["data"], "check_max_len": {"path": "data", "max": 0}},
            {"name": "req_list", "method": "GET", "path": "/api/permission/request?directory=${DIR_Q}", "check_paths": ["data"], "check_max_len": {"path": "data", "max": 0}},
        ],
        "check_files": ["once.txt", "rejected.txt"],
    })
    add({
        "id": "perm_always_saves_and_deletes",
        "family": "permissions_policy",
        "kind": "server_api",
        "config_overrides": {
            "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}],
        },
        "llm_script": {
            "title_text": "Perm Always",
            "prompt_rules": [
                {
                    "contains": "TRIGGER_ALWAYS",
                    "match_last_user": True,
                    "tool_call_id": "p_alw",
                    "before_tool": {"tool_calls": [{"id": "p_alw", "name": "shell", "arguments": {"command": "echo ALWAYS_OK > always.txt"}}]},
                    "response": {"text": "ALWAYS_DONE"},
                },
                {
                    "contains": "TRIGGER_REUSE",
                    "match_last_user": True,
                    "tool_call_id": "p_reuse",
                    "before_tool": {"tool_calls": [{"id": "p_reuse", "name": "shell", "arguments": {"command": "echo REUSE_OK > reuse.txt"}}]},
                    "response": {"text": "REUSE_DONE"},
                },
                {
                    "contains": "TRIGGER_AFTER_DEL",
                    "match_last_user": True,
                    "tool_call_id": "p_del",
                    "before_tool": {"tool_calls": [{"id": "p_del", "name": "shell", "arguments": {"command": "echo AFTER_DEL > after_del.txt"}}]},
                    "response": {"text": "AFTER_DEL_DONE"},
                },
            ],
            "final_text": "DONE",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Always Perm"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_ALWAYS", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll", "action": "poll_permission", "session_id": "${sid}", "expect_action": "shell", "expect_resource_contains": "ALWAYS_OK", "save_as": "pid"},
            {"name": "reply_always", "method": "POST", "path": "/api/session/${sid}/permission/${pid}/reply?directory=${DIR_Q}", "body": {"decision": "always"}},
            {"name": "wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}, "check_files_after": ["always.txt"]},
            {
                "name": "saved_list",
                "method": "GET",
                "path": "/api/permission/saved?directory=${DIR_Q}",
                "save": {"saved_id": "data.0.id"},
                "check_min_len": {"path": "data", "min": 1},
                "check_contains": ["\"shell\"", "echo"],
                "check_records": [
                    {"match": {"action": "shell"}, "contains": {"resource": "echo"}, "nonempty": ["id"]},
                ],
            },
            {"name": "prompt_reuse", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_REUSE", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_reuse", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}, "check_files_after": ["reuse.txt"]},
            {"name": "saved_del", "method": "DELETE", "path": "/api/permission/saved/${saved_id}?directory=${DIR_Q}"},
            {"name": "saved_list_after", "method": "GET", "path": "/api/permission/saved?directory=${DIR_Q}", "check_not_contains": ["${saved_id}"], "check_max_len": {"path": "data", "max": 0}},
            {"name": "prompt_after_del", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_AFTER_DEL", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll_after_del", "action": "poll_permission", "session_id": "${sid}", "expect_action": "shell", "expect_resource_contains": "AFTER_DEL", "save_as": "pid_del"},
            {"name": "reply_reject_del", "method": "POST", "path": "/api/session/${sid}/permission/${pid_del}/reply?directory=${DIR_Q}", "body": {"decision": "reject", "message": "deleted saved rule"}},
            {"name": "wait_after_del", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
        ],
        "check_files": ["always.txt", "reuse.txt", "after_del.txt"],
    })

    # =========================================================================
    # Family 7: session_lifecycle_history (3 cases)
    # =========================================================================
    add({
        "id": "session_crud_switch_command_instructions_shell",
        "family": "session_lifecycle_history",
        "kind": "server_api",
        "config_overrides": {
            "commands": {"ping": {"description": "Ping cmd", "template": "PING_TEMPLATE_99"}},
        },
        "llm_script": {
            "title_text": "Lifecycle",
            "prompt_rules": [{"contains": "PING_TEMPLATE_99", "response": {"text": "PONG_99"}}],
            "final_text": "SESSION_HELLO_OK",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Initial Title"}, "save": {"sid": "data.id"}},
            {"name": "create_keep", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Keep Active Session"}, "save": {"sid_keep": "data.id"}},
            {"name": "get", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "patch", "method": "PATCH", "path": "/api/session/${sid}?directory=${DIR_Q}", "body": {"title": "Updated Title"}},
            {"name": "get_after_patch", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "active", "method": "GET", "path": "/api/session/active?directory=${DIR_Q}", "check_paths": ["data"]},
            {"name": "switch_plan", "method": "POST", "path": "/api/session/${sid}/agent?directory=${DIR_Q}", "body": {"agent": "plan"}},
            {"name": "get_after_plan", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.agent"]},
            {"name": "switch_build", "method": "POST", "path": "/api/session/${sid}/agent?directory=${DIR_Q}", "body": {"agent": "build"}},
            {"name": "switch_model", "method": "POST", "path": "/api/session/${sid}/model?directory=${DIR_Q}", "body": {"model": {"providerID": "mock", "id": "mock-fast"}}},
            {"name": "get_after_model", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.agent", "data.model.providerID", "data.model.id"]},
            {"name": "instr_put", "method": "PUT", "path": "/api/experimental/session/${sid}/instructions/entries/style?directory=${DIR_Q}", "body": {"value": "be concise"}},
            {
                "name": "instr_list",
                "method": "GET",
                "path": "/api/experimental/session/${sid}/instructions/entries?directory=${DIR_Q}",
                "check_contains": ["be concise"],
                "check_records": [{"match": {"key": "style", "value": "be concise"}}],
            },
            {"name": "instr_del", "method": "DELETE", "path": "/api/experimental/session/${sid}/instructions/entries/style?directory=${DIR_Q}"},
            {"name": "ses_shell", "method": "POST", "path": "/api/session/${sid}/shell?directory=${DIR_Q}", "body": {"command": "echo SES_SHELL_OK"}},
            {"name": "wait_sh", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "cmd_run", "method": "POST", "path": "/api/session/${sid}/command?directory=${DIR_Q}", "body": {"name": "ping", "text": ""}},
            {"name": "wait_cmd", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "save_raw_as": "listed_msgs",
                "save_message_id_matching": {"asst_mid": {"type": "assistant", "contains": "PONG_99"}},
                "check_min_len": {"path": "data", "min": 2},
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "PING_TEMPLATE_99"},
                        {"type": "assistant", "contains": "PONG_99"},
                    ],
                    "required_text": ["SES_SHELL_OK"],
                },
            },
            {
                "name": "msg_get",
                "method": "GET",
                "path": "/api/session/${sid}/message/${asst_mid}?directory=${DIR_Q}",
                "check_paths": ["data.type"],
                "check_matches_listed_message": {
                    "from_raw": "listed_msgs",
                    "id_var": "asst_mid",
                    "expected_type": "assistant",
                    "contains": "PONG_99",
                },
            },
            {"name": "inbox", "method": "GET", "path": "/api/session/${sid}/inbox?directory=${DIR_Q}", "check_paths": ["data"], "check_contains": ["data"]},
            {
                "name": "ses_log",
                "method": "GET",
                "path": "/api/experimental/session/${sid}/log?directory=${DIR_Q}",
                "raw_response": True,
                "check_media_type": "text/event-stream",
                "check_sse_frames": [{"type": "log.synced", "session_id": "${sid}"}],
            },
            {"name": "ctx_raw", "method": "GET", "path": "/api/experimental/session/${sid}/context/raw?directory=${DIR_Q}", "check_exact_paths": {"data.sessionID": "${sid}"}, "check_min_len": {"path": "data.parts", "min": 1}, "check_contains": ["${sid}"]},
            {
                "name": "stats",
                "method": "GET",
                "path": "/api/experimental/session/stats?directory=${DIR_Q}",
                "check_paths": ["data.sessions", "data.prompts", "data.steps", "data.tokens.input", "data.tokens.output", "data.tools.totals.calls"],
                "check_min_nums": [
                    {"path": "data.sessions", "min": 1},
                    {"path": "data.prompts", "min": 1},
                    {"path": "data.steps", "min": 1},
                    {"path": "data.tokens.input", "min": 1},
                ],
            },
            {"name": "archive_on", "method": "PATCH", "path": "/api/session/${sid}?directory=${DIR_Q}", "body": {"archived": True}},
            {
                "name": "archive_list_only",
                "method": "GET",
                "path": "/api/session?directory=${DIR_Q}&archived=true",
                "check_contains": ["${sid}"],
                "check_not_contains": ["${sid_keep}"],
                "check_session_list_records": {"require": [{"id": "${sid}", "title": "Updated Title"}]},
            },
            {
                "name": "active_list_excludes_archived",
                "method": "GET",
                "path": "/api/session?directory=${DIR_Q}&archived=false",
                "check_contains": ["${sid_keep}"],
                "check_not_contains": ["${sid}"],
                "check_session_list_records": {"require": [{"id": "${sid_keep}", "title": "Keep Active Session"}]},
            },
            {"name": "archive_repeat", "method": "PATCH", "path": "/api/session/${sid}?directory=${DIR_Q}", "body": {"archived": True}},
            {"name": "archive_off", "method": "PATCH", "path": "/api/session/${sid}?directory=${DIR_Q}", "body": {"archived": False}},
            {
                "name": "active_list_restored",
                "method": "GET",
                "path": "/api/session?directory=${DIR_Q}&archived=false",
                "check_contains": ["${sid}", "${sid_keep}"],
                "check_session_list_records": {
                    "require": [
                        {"id": "${sid}", "title": "Updated Title"},
                        {"id": "${sid_keep}", "title": "Keep Active Session"},
                    ]
                },
            },
            {"name": "archive_list_cleared", "method": "GET", "path": "/api/session?directory=${DIR_Q}&archived=true", "check_not_contains": ["${sid}"]},
            {
                "name": "msgs_after_unarchive",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "PING_TEMPLATE_99"},
                        {"type": "assistant", "contains": "PONG_99"},
                    ],
                    "required_text": ["SES_SHELL_OK"],
                },
            },
            {"name": "delete", "method": "DELETE", "path": "/api/session/${sid}?directory=${DIR_Q}"},
            {"name": "get_after_del", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}"},
        ],
    })
    add({
        "id": "session_forms_create_list_get_cancel",
        "family": "session_lifecycle_history",
        "kind": "server_api",
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Form Session"}, "save": {"sid": "data.id"}},
            {"name": "form_create", "method": "POST", "path": "/api/session/${sid}/form?directory=${DIR_Q}", "body": {"title": "Need Choice", "fields": [{"key": "env", "type": "string", "label": "Environment"}, {"key": "ok", "type": "boolean", "label": "Confirm"}]}, "save": {"fid": "data.id"}},
            {
                "name": "form_list",
                "method": "GET",
                "path": "/api/session/${sid}/form?directory=${DIR_Q}",
                "check_contains": ["Need Choice"],
                "check_form_records": {
                    "required": [
                        {
                            "id": "${fid}",
                            "sessionID": "${sid}",
                            "title": "Need Choice",
                            "fields": [{"key": "env", "type": "string"}, {"key": "ok", "type": "boolean"}],
                        }
                    ]
                },
            },
            {
                "name": "form_get",
                "method": "GET",
                "path": "/api/session/${sid}/form/${fid}?directory=${DIR_Q}",
                "check_paths": ["data.state.status"],
                "check_form_records": {
                    "single": {
                        "id": "${fid}",
                        "sessionID": "${sid}",
                        "title": "Need Choice",
                        "fields": [{"key": "env", "type": "string"}, {"key": "ok", "type": "boolean"}],
                        "status": "pending",
                    }
                },
            },
            {"name": "form_reply", "method": "POST", "path": "/api/session/${sid}/form/${fid}/reply?directory=${DIR_Q}", "body": {"answer": {"env": "prod", "ok": True}}},
            {
                "name": "form_get2",
                "method": "GET",
                "path": "/api/session/${sid}/form/${fid}?directory=${DIR_Q}",
                "check_paths": ["data.state.status"],
                "check_form_records": {
                    "single": {
                        "id": "${fid}",
                        "sessionID": "${sid}",
                        "title": "Need Choice",
                        "fields": [{"key": "env", "type": "string"}, {"key": "ok", "type": "boolean"}],
                        "status": "answered",
                        "answer": {"env": "prod", "ok": True},
                    }
                },
            },
            {"name": "form_create2", "method": "POST", "path": "/api/session/${sid}/form?directory=${DIR_Q}", "body": {"title": "Cancel Me", "fields": [{"key": "note", "type": "string", "label": "Note"}]}, "save": {"fid2": "data.id"}},
            {"name": "form_cancel", "method": "DELETE", "path": "/api/session/${sid}/form/${fid2}?directory=${DIR_Q}&message=declined"},
            {
                "name": "form_cancel_get",
                "method": "GET",
                "path": "/api/session/${sid}/form/${fid2}?directory=${DIR_Q}",
                "check_paths": ["data.state.status"],
                "check_form_records": {
                    "single": {
                        "id": "${fid2}",
                        "sessionID": "${sid}",
                        "title": "Cancel Me",
                        "fields": [{"key": "note", "type": "string"}],
                        "status": "cancelled",
                        "message": "declined",
                    }
                },
            },
            {
                "name": "form_list_after_cancel",
                "method": "GET",
                "path": "/api/session/${sid}/form?directory=${DIR_Q}",
                "check_form_records": {"absent_ids": ["${fid2}"]},
            },
        ],
    })

    # =========================================================================
    # Family 8: session_git_fork_revert_compact (2 cases)
    # =========================================================================
    add({
        "id": "session_fork_diff_context_compact_export_import",
        "family": "session_git_fork_revert_compact",
        "kind": "server_api",
        "files": {"code.py": "x = 1\n", "moved_dir/.keep": ""},
        "llm_script": {
            "title_text": "Fork & Diff",
            "steps": [
                {"tool_calls": [{"id": "ed1", "name": "edit", "arguments": {"path": "${WORK}/code.py", "oldString": "x = 1", "newString": "x = 2"}}]},
            ],
            "final_text": "UPDATED_X_TO_2",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Fork Source"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Update x to 2", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}, "check_files_after": ["code.py"]},
            {
                "name": "msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "save": {"msg0": "data.0.id", "user_mid": "data.-1.id"},
                "check_min_len": {"path": "data", "min": 3},
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Update x to 2"},
                        {"type": "assistant", "contains": "UPDATED_X_TO_2"},
                    ],
                    "required_tools": [
                        {"name_contains": "edit", "status": "completed", "nonempty_output": True},
                    ],
                },
            },
            {
                "name": "diff",
                "method": "GET",
                "path": "/api/session/${sid}/diff?directory=${DIR_Q}",
                "check_contains": ["code.py"],
                "check_diff_entries": [
                    {
                        "file": "code.py",
                        "status": "modified",
                        "min_additions": 1,
                        "min_deletions": 1,
                        "patch_contains": ["-x = 1", "+x = 2"],
                    }
                ],
            },
            {
                "name": "context",
                "method": "GET",
                "path": "/api/session/${sid}/context?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Update x to 2"},
                        {"type": "assistant", "contains": "UPDATED_X_TO_2"},
                    ],
                    "required_tools": [
                        {"name_contains": "edit", "status": "completed", "nonempty_output": True},
                    ],
                },
            },
            {
                "name": "ctx_usage",
                "method": "GET",
                "path": "/api/experimental/session/${sid}/context/usage?directory=${DIR_Q}",
                "check_exact_paths": {"data.sessionID": "${sid}"},
                "check_paths": ["data.compacted", "data.compactionCount"],
                "check_min_nums": [
                    {"path": "data.throughSeq", "min": 1},
                    {"path": "data.estimatedTotal", "min": 1},
                ],
            },
            {"name": "rev_stage", "method": "POST", "path": "/api/session/${sid}/revert/stage?directory=${DIR_Q}", "body": {"messageID": "${user_mid}", "files": True}, "check_exact_paths": {"data.messageID": "${user_mid}"}, "check_files_after": ["code.py"]},
            {"name": "ses_staged", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_exact_paths": {"data.revert.messageID": "${user_mid}"}},
            {"name": "rev_clear", "method": "DELETE", "path": "/api/session/${sid}/revert?directory=${DIR_Q}", "check_files_after": ["code.py"]},
            {"name": "ses_cleared", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.revert"]},
            {
                "name": "msgs_restored",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_min_len": {"path": "data", "min": 3},
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Update x to 2"},
                        {"type": "assistant", "contains": "UPDATED_X_TO_2"},
                    ],
                    "required_tools": [
                        {"name_contains": "edit", "status": "completed", "nonempty_output": True},
                    ],
                },
            },
            {"name": "fork", "method": "POST", "path": "/api/session/${sid}/fork?directory=${DIR_Q}", "body": {}, "save": {"fk": "data.id"}},
            {"name": "fk_get", "method": "GET", "path": "/api/session/${fk}?directory=${DIR_Q}", "check_min_len": {"path": "data.id", "min": 5}},
            {"name": "synthetic", "method": "POST", "path": "/api/session/${fk}/synthetic?directory=${DIR_Q}", "body": {"text": "SYNTH_NOTE_42", "description": "Synthetic Note", "resume": False}},
            {
                "name": "fk_inbox",
                "method": "GET",
                "path": "/api/session/${fk}/inbox?directory=${DIR_Q}",
                "check_contains": ["SYNTH_NOTE_42"],
                "check_records": [
                    {"match": {"sessionID": "${fk}"}, "contains": {"payload.text|text|content": "SYNTH_NOTE_42"}, "nonempty": ["id"]},
                ],
            },
            {"name": "move_fk", "method": "POST", "path": "/api/session/${fk}/move", "body": {"directory": "${WORK}/moved_dir"}},
            {"name": "fk_after_move", "method": "GET", "path": "/api/session/${fk}", "check_paths": ["data.subpath", "data.location.directory"]},
            {
                "name": "moved_dir_list",
                "method": "GET",
                "path": "/api/session?directory=${WORK_MOVED_Q}",
                "check_contains": ["${fk}"],
                "check_session_list_records": {"require": [{"id": "${fk}", "directory": "${WORK}/moved_dir"}]},
            },
            {"name": "export", "method": "GET", "path": "/api/experimental/session/${sid}/export?directory=${DIR_Q}", "check_contains": ["Fork Source"], "save_raw_as": "exported_session"},
            {"name": "import_roundtrip", "action": "import_exported", "from_raw": "exported_session", "title": "Imported Fork Session", "save_as": "imp_sid"},
            {"name": "import_get", "method": "GET", "path": "/api/session/${imp_sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {
                "name": "import_msgs",
                "method": "GET",
                "path": "/api/session/${imp_sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Update x to 2"},
                        {"type": "assistant", "contains": "UPDATED_X_TO_2"},
                    ],
                    "required_tools": [
                        {"name_contains": "edit", "status": "completed", "nonempty_output": True},
                    ],
                },
            },
            {"name": "rev_stage2", "method": "POST", "path": "/api/session/${sid}/revert/stage?directory=${DIR_Q}", "body": {"messageID": "${user_mid}", "files": True}, "check_exact_paths": {"data.messageID": "${user_mid}"}},
            {"name": "rev_commit", "method": "POST", "path": "/api/session/${sid}/revert/commit?directory=${DIR_Q}", "body": {}},
            {"name": "msgs_after_commit", "method": "GET", "path": "/api/session/${sid}/message?directory=${DIR_Q}", "check_max_len": {"path": "data", "max": 0}},
            {"name": "rev_clear_after_commit", "method": "DELETE", "path": "/api/session/${sid}/revert?directory=${DIR_Q}"},
        ],
        "check_files": ["code.py"],
    })
    add({
        "id": "session_interrupt_compact_and_background",
        "family": "session_git_fork_revert_compact",
        "kind": "server_api",
        "files": {"note.txt": "original\n"},
        "config_overrides": {"permission": {"*": "allow"}},
        "llm_script": {
            "title_text": "Interrupt & Compact",
            "prompt_rules": [
                {
                    "contains": "You MUST summarize the conversation above",
                    "allow_no_tools": True,
                    "response": {"text": "## Objective\n- Retain COMPACT_SUMMARY_RETAINED_991.\n\n## Work State\n### Completed\n- Stored REMEMBER_FACT_991.\n"},
                },
                {
                    "contains": "STREAM_SLOW_ABORT",
                    "match_last_user": True,
                    "response": {
                        "chunks": ["INT_CHUNK_1 ", "INT_CHUNK_2 ", "INT_CHUNK_3 ", "INT_CHUNK_4 ", "INT_CHUNK_5 "],
                        "chunk_delay_s": 0.45,
                        "tool_calls": [{"id": "late_w", "name": "write", "arguments": {"path": "${WORK}/late_after_interrupt.txt", "content": "BAD_LATE_WRITE"}}],
                    },
                },
                {
                    "contains": "AFTER_INTERRUPT",
                    "match_last_user": True,
                    "response": {"text": "RECOVERED_AFTER_INTERRUPT_OK"},
                },
                {
                    "contains": "RUN_BG_CANCEL_SHELL",
                    "match_last_user": True,
                    "tool_call_id": "bg_sh_cancel",
                    "before_tool": {"tool_calls": [{"id": "bg_sh_cancel", "name": "shell", "arguments": {"command": "python3 -c \"import pathlib,time; pathlib.Path('${WORK}/bg_cancel_started').write_text('1'); d=time.time()+12; [time.sleep(0.05) for _ in iter(lambda: time.time()<d and not pathlib.Path('${WORK}/bg_cancel_release').exists(), False)]; pathlib.Path('${WORK}/bg_cancel_late.txt').write_text('SHOULD_NOT_WRITE')\""}}]},
                    "response": {"text": "BG_CANCEL_DONE"},
                },
                {
                    "contains": "RUN_BG_SHELL",
                    "match_last_user": True,
                    "tool_call_id": "bg_sh1",
                    "before_tool": {"tool_calls": [{"id": "bg_sh1", "name": "shell", "arguments": {"command": "python3 -c \"import pathlib,time; pathlib.Path('${WORK}/bg_started').write_text('1'); d=time.time()+12; [time.sleep(0.05) for _ in iter(lambda: time.time()<d and not pathlib.Path('${WORK}/bg_release').exists(), False)]; print('BG_RES_' + str(19*23))\""}}]},
                    "response": {"text": "BG_SHELL_COMPLETE"},
                },
                {
                    "contains": "REMEMBER_FACT_991",
                    "match_last_user": True,
                    "response": {"text": "STORED_FACT_991"},
                },
                {
                    "contains": "CHECK_POST_COMPACT",
                    "match_last_user": True,
                    "response": {"text": "POST_COMPACT_REPLY_OK"},
                },
            ],
            "final_text": "FALLBACK_DONE",
        },
        "steps": [
            {"name": "create_int", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Interrupt Session"}, "save": {"sid_i": "data.id"}},
            {"name": "prompt_slow", "method": "POST", "path": "/api/session/${sid_i}/prompt?directory=${DIR_Q}", "body": {"text": "STREAM_SLOW_ABORT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_delta", "action": "wait_first_chunk", "timeout": 10.0},
            {"name": "interrupt", "method": "POST", "path": "/api/session/${sid_i}/interrupt?directory=${DIR_Q}", "body": {}},
            {"name": "wait_int", "action": "sleep", "seconds": 0.6},
            {"name": "prompt_after", "method": "POST", "path": "/api/session/${sid_i}/prompt?directory=${DIR_Q}", "body": {"text": "AFTER_INTERRUPT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_after", "method": "POST", "path": "/api/experimental/session/${sid_i}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs_int",
                "method": "GET",
                "path": "/api/session/${sid_i}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "STREAM_SLOW_ABORT"},
                        {"type": "user", "contains": "AFTER_INTERRUPT"},
                        {"type": "assistant", "contains": "RECOVERED_AFTER_INTERRUPT_OK"},
                    ],
                },
            },
            {"name": "create_bg", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "BG Session"}, "save": {"sid_bg": "data.id"}},
            {"name": "prompt_bg", "method": "POST", "path": "/api/session/${sid_bg}/prompt?directory=${DIR_Q}", "body": {"text": "RUN_BG_SHELL", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_bg_start", "action": "wait_file", "file": "bg_started", "timeout": 10.0},
            {"name": "bg_move", "method": "POST", "path": "/api/session/${sid_bg}/background", "body": {}},
            {"name": "wait_bg_fg_free", "method": "POST", "path": "/api/experimental/session/${sid_bg}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "jobs_running",
                "method": "GET",
                "path": "/api/experimental/job",
                "check_min_len": {"path": "data", "min": 1},
                "check_records": [
                    {"match": {"sessionID": "${sid_bg}", "status": "running"}, "nonempty": ["id"], "save": {"bg_job_id": "id"}},
                ],
            },
            {
                "name": "msgs_bg_while_held",
                "method": "GET",
                "path": "/api/session/${sid_bg}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "RUN_BG_SHELL"},
                        {"type": "assistant", "contains": "FALLBACK_DONE"},
                    ],
                    "required_tools": [{"name_contains": "shell", "status": "completed", "nonempty_output": True}],
                    "forbidden_text": ["BG_RES_437"],
                },
            },
            {"name": "release_bg", "action": "touch_file", "file": "bg_release", "content": "go"},
            {"name": "sleep_bg_finish", "action": "sleep", "seconds": 1.2},
            {"name": "wait_bg_done2", "method": "POST", "path": "/api/experimental/session/${sid_bg}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs_bg",
                "method": "GET",
                "path": "/api/session/${sid_bg}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "RUN_BG_SHELL"},
                        {"type": "assistant", "contains": "FALLBACK_DONE"},
                    ],
                    "required_tools": [{"name_contains": "shell", "status": "completed", "nonempty_output": True}],
                    "required_text": ["BG_RES_437"],
                },
            },
            {"name": "create_bgc", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "BG Cancel Session"}, "save": {"sid_bgc": "data.id"}},
            {"name": "prompt_bgc", "method": "POST", "path": "/api/session/${sid_bgc}/prompt?directory=${DIR_Q}", "body": {"text": "RUN_BG_CANCEL_SHELL", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_bgc_start", "action": "wait_file", "file": "bg_cancel_started", "timeout": 10.0},
            {"name": "bgc_move", "method": "POST", "path": "/api/session/${sid_bgc}/background", "body": {}},
            {"name": "wait_bgc_fg_free", "method": "POST", "path": "/api/experimental/session/${sid_bgc}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "jobs_running_cancel",
                "method": "GET",
                "path": "/api/experimental/job",
                "check_min_len": {"path": "data", "min": 1},
                "check_records": [
                    {"match": {"sessionID": "${sid_bgc}", "status": "running"}, "nonempty": ["id"], "save": {"cancel_job_id": "id"}},
                ],
            },
            {"name": "job_cancel", "method": "POST", "path": "/api/experimental/job/${cancel_job_id}/cancel", "body": {}},
            {"name": "release_bgc", "action": "touch_file", "file": "bg_cancel_release", "content": "go"},
            {"name": "sleep_bgc", "action": "sleep", "seconds": 0.8},
            {"name": "jobs_after_cancel", "method": "GET", "path": "/api/experimental/job", "check_not_contains": ["\"running\""]},
            {"name": "create_cmp", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Compact Session"}, "save": {"sid_c": "data.id"}},
            {"name": "prompt_seed", "method": "POST", "path": "/api/session/${sid_c}/prompt?directory=${DIR_Q}", "body": {"text": "REMEMBER_FACT_991", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_seed", "method": "POST", "path": "/api/experimental/session/${sid_c}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "compact", "method": "POST", "path": "/api/session/${sid_c}/compact", "body": {}},
            {"name": "wait_cmp", "method": "POST", "path": "/api/experimental/session/${sid_c}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "usage_after", "method": "GET", "path": "/api/experimental/session/${sid_c}/context/usage?directory=${DIR_Q}", "check_paths": ["data.compacted", "data.compactionCount"], "check_min_num": {"path": "data.estimatedTotal", "min": 1}},
            {"name": "prompt_post_cmp", "method": "POST", "path": "/api/session/${sid_c}/prompt?directory=${DIR_Q}", "body": {"text": "CHECK_POST_COMPACT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_post_cmp", "method": "POST", "path": "/api/experimental/session/${sid_c}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs_cmp",
                "method": "GET",
                "path": "/api/session/${sid_c}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 4,
                    "ordered_turns": [
                        {"type": "user", "contains": "REMEMBER_FACT_991"},
                        {"type": "assistant", "contains": "STORED_FACT_991"},
                        {"type": "user", "contains": "CHECK_POST_COMPACT"},
                        {"type": "assistant", "contains": "POST_COMPACT_REPLY_OK"},
                    ],
                    "required_records": [
                        {"types": ["compaction", "synthetic", "system"], "contains": "COMPACT_SUMMARY_RETAINED_991"},
                    ],
                },
            },
        ],
        "check_llm_request_contains": ["COMPACT_SUMMARY_RETAINED_991"],
        "check_files": ["late_after_interrupt.txt", "bg_cancel_late.txt"],
    })
    add({
        "id": "tools_question_and_subagent_completion",
        "family": "tools_shell_codemode_web",
        "kind": "server_api",
        "files": {"secret.txt": "CHILD_SECRET_789\n"},
        "config_overrides": {"permission": {"*": "allow"}},
        "llm_script": {
            "title_text": "Question & Subagent",
            "prompt_rules": [
                {
                    "contains": "ASK_TARGET_ENV",
                    "tool_call_id": "q_tool_1",
                    "before_tool": {
                        "tool_calls": [{
                            "id": "q_tool_1",
                            "name": "question",
                            "arguments": {
                                "questions": [{
                                    "question": "Pick target environment?",
                                    "header": "Target",
                                    "options": [
                                        {"label": "Staging", "description": "Staging environment"},
                                        {"label": "Prod", "description": "Production environment"},
                                    ],
                                }]
                            },
                        }]
                    },
                    "response": {"text": "QUESTION_ANSWER_STAGING_OK"},
                },
                {
                    "contains": "CHILD_SECRET_789",
                    "response": {"text": "CHILD_FOUND_789"},
                },
                {
                    "contains": "CHILD_TASK_READ_SECRET",
                    "tool_call_id": "child_read_1",
                    "before_tool": {"tool_calls": [{"id": "child_read_1", "name": "read", "arguments": {"path": "${WORK}/secret.txt"}}]},
                    "response": {"text": "CHILD_FOUND_789"},
                },
                {
                    "contains": "CHILD_FOUND_789",
                    "response": {"text": "PARENT_OBSERVED_CHILD_789"},
                },
                {
                    "contains": "DELEGATE_SECRET_TASK",
                    "tool_call_id": "sub_del_1",
                    "before_tool": {
                        "tool_calls": [{
                            "id": "sub_del_1",
                            "name": "subagent",
                            "arguments": {
                                "agent": "explore",
                                "description": "Read secret file",
                                "prompt": "CHILD_TASK_READ_SECRET: read ${WORK}/secret.txt and report its contents.",
                            },
                        }]
                    },
                    "response": {"text": "PARENT_DELEGATED_WAIT"},
                },
            ],
            "final_text": "UNEXPECTED_FALLBACK",
        },
        "steps": [
            {"name": "create_q", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Question Session"}, "save": {"sid_q": "data.id"}},
            {"name": "prompt_q", "method": "POST", "path": "/api/session/${sid_q}/prompt?directory=${DIR_Q}", "body": {"text": "ASK_TARGET_ENV", "model": {"providerID": "mock", "id": "mock-1"}}},
            {
                "name": "poll_q",
                "action": "poll_form",
                "session_id": "${sid_q}",
                "expect_prompt_contains": "Pick target environment?",
                "expect_options": ["Staging", "Prod"],
                "expect_field_types": ["string", "select", "enum", "choice", "single_select"],
                "select_option": "Staging",
                "save_option_as": "fval",
                "save_as": "fid",
                "save_key_as": "fkey",
            },
            {"name": "reply_q", "method": "POST", "path": "/api/session/${sid_q}/form/${fid}/reply?directory=${DIR_Q}", "body": {"answer": {"${fkey}": "${fval}"}}},
            {"name": "wait_q", "method": "POST", "path": "/api/experimental/session/${sid_q}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs_q",
                "method": "GET",
                "path": "/api/session/${sid_q}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "ASK_TARGET_ENV"},
                        {"type": "assistant", "contains": "QUESTION_ANSWER_STAGING_OK"},
                    ],
                    "required_tools": [
                        {"name_contains": "question", "status": "completed", "output_contains": "Staging"},
                    ],
                },
            },
            {"name": "create_sub", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Subagent Parent"}, "save": {"sid_s": "data.id"}},
            {"name": "prompt_sub", "method": "POST", "path": "/api/session/${sid_s}/prompt?directory=${DIR_Q}", "body": {"text": "DELEGATE_SECRET_TASK", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_sub1", "method": "POST", "path": "/api/experimental/session/${sid_s}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "sleep_sub", "action": "sleep", "seconds": 1.5},
            {"name": "wait_sub2", "method": "POST", "path": "/api/experimental/session/${sid_s}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs_sub",
                "method": "GET",
                "path": "/api/session/${sid_s}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "DELEGATE_SECRET_TASK"},
                        {"type": "assistant", "contains": "PARENT_OBSERVED_CHILD_789"},
                    ],
                    "required_tools": [
                        {"name_contains": "subagent", "status": "completed", "nonempty_output": True},
                    ],
                },
            },
        ],
        "check_llm_request_contains": ["Staging", "CHILD_SECRET_789"],
    })

    # =========================================================================
    # Family 9: server_auth_openapi_sse (2 cases)
    # =========================================================================
    add({
        "id": "server_auth_cors_openapi_sse_cli_api",
        "family": "server_auth_openapi_sse",
        "kind": "server_api",
        "serve_args": ["--cors", "http://example.local"],
        "subscribe_sse": True,
        "sse_check": {
            "required_event_payloads": [
                {"type": "session.created", "contains": ["SSE Trigger"]},
            ],
        },
        "steps": [
            {"name": "unauth_info", "method": "GET", "path": "/api/info", "auth": False, "check_paths": ["_tag"]},
            {"name": "wrong_pw_info", "method": "GET", "path": "/api/info", "auth_password": "wrong-password-999", "check_paths": ["_tag"]},
            {"name": "unauth_openapi", "method": "GET", "path": "/openapi.json", "auth": False},
            {"name": "auth_info", "method": "GET", "path": "/api/info", "check_paths": ["version"]},
            {
                "name": "auth_openapi",
                "method": "GET",
                "path": "/openapi.json",
                "check_paths": ["openapi", "info.title"],
                "check_min_len": {"path": "paths", "min": 100},
                "check_openapi_paths": [
                    "/api/info",
                    "/api/session",
                    "/api/session/{sessionID}/prompt",
                    "/api/permission/request",
                    "/api/vcs/diff",
                    "/api/worktree",
                    "/api/pty",
                    "/api/mcp",
                ],
            },
            {"name": "not_found", "method": "GET", "path": "/api/does-not-exist-xyz"},
            {"name": "bad_payload", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": 12345}, "check_paths": ["_tag"]},
            {"name": "cors_hdr", "method": "GET", "path": "/api/info", "headers": {"Origin": "http://example.local"}, "check_headers": ["access-control-allow-origin"], "check_header_values": {"access-control-allow-origin": "http://example.local"}},
            {"name": "cors_disallowed", "method": "GET", "path": "/api/info", "headers": {"Origin": "http://evil.example"}, "check_header_values": {"access-control-allow-origin": None}},
            {"name": "create_for_sse", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "SSE Trigger"}},
            {"name": "cli_api_op", "action": "cli_api", "args": ["api", "server.info"], "check_json": True},
            {"name": "cli_api_raw", "action": "cli_api", "args": ["api", "GET", "/api/info"], "check_json": True},
        ],
    })
    add({
        "id": "sse_streaming_event_contract",
        "family": "server_auth_openapi_sse",
        "kind": "server_api",
        "subscribe_sse": True,
        "llm_script": {
            "title_text": "SSE Contract",
            "prompt_rules": [
                {
                    "contains": "STREAM_SSE_CONTRACT",
                    "response": {"chunks": ["SSE_ALPHA_11 ", "SSE_BETA_22"], "gate_after_first": True, "gate_file": "${GATE_FILE}"},
                }
            ],
            "final_text": "SSE_FALLBACK",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "SSE Stream Session"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "STREAM_SSE_CONTRACT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "STREAM_SSE_CONTRACT"},
                        {"type": "assistant", "contains_all": ["SSE_ALPHA_11", "SSE_BETA_22"]},
                    ],
                },
            },
        ],
        "sse_check": {
            "session_var": "sid",
            "gate_on_needle": "SSE_ALPHA_11",
            "contains": ["SSE_ALPHA_11", "SSE_BETA_22"],
            "distinct_deltas": ["SSE_ALPHA_11", "SSE_BETA_22"],
            "expected_text": "SSE_ALPHA_11 SSE_BETA_22",
            "required_event_payloads": [
                {"type": "session.created", "contains": ["${sid}", "SSE Stream Session"]},
                {"type": "session.text.started", "contains": ["${sid}"]},
                {"type": "session.text.ended", "contains": ["${sid}", "SSE_ALPHA_11 SSE_BETA_22"]},
            ],
            "check_delta_before_idle": True,
        },
    })
    add({
        "id": "server_unset_password_startup",
        "family": "server_auth_openapi_sse",
        "kind": "server_api",
        "unset_password": True,
        "steps": [
            {"name": "info_unauth", "method": "GET", "path": "/api/info", "auth": False},
            {"name": "info_gen_pw", "method": "GET", "path": "/api/info", "auth": True, "check_paths": ["version"]},
        ],
    })

    # =========================================================================
    # Family 10: fs_vcs_worktree_api (3 cases)
    # =========================================================================
    add({
        "id": "fs_vcs_worktree_project_location",
        "family": "fs_vcs_worktree_api",
        "kind": "server_api",
        "subscribe_sse": True,
        "sse_check": {
            "required_event_payloads": [
                {"type": "filesystem.changed", "contains": ["written_via_api.txt"]},
            ],
        },
        "git_extra_branches": ["feature-qa"],
        "git_checkout_branch": "feature-qa",
        "files": {"alpha.py": "VAL = 1\n", "nested/beta.txt": "hello beta\n"},
        "post_commit_files": {"alpha.py": "VAL = 2\n", "untracked.txt": "new file\n"},
        "steps": [
            {
                "name": "fs_list",
                "method": "GET",
                "path": "/api/fs/list?directory=${DIR_Q}",
                "check_contains": ["alpha.py"],
                "check_fs_entries": {
                    "entries": [
                        {"path": "alpha.py", "type": "file"},
                        {"path": "nested", "type": "directory"},
                    ]
                },
            },
            {"name": "fs_read", "method": "GET", "path": "/api/fs/read/alpha.py?directory=${DIR_Q}", "raw_response": True, "check_body": True, "check_media_type_not": "application/json", "check_contains": ["VAL = 2"]},
            {"name": "fs_write", "method": "POST", "path": "/api/experimental/fs/write?location[directory]=${DIR_Q}&path=written_via_api.txt", "raw_body": "API_WRITE_OK\n", "headers": {"Content-Type": "application/octet-stream"}, "check_files_after": ["written_via_api.txt"]},
            {"name": "fs_read_written", "method": "GET", "path": "/api/fs/read/written_via_api.txt?directory=${DIR_Q}", "raw_response": True, "check_body": True, "check_media_type_not": "application/json", "check_contains": ["API_WRITE_OK"]},
            {"name": "fs_watch_add", "method": "POST", "path": "/api/experimental/fs/watch?location[directory]=${DIR_Q}", "body": {"path": "written_via_api.txt"}},
            {"name": "fs_watch_sleep", "action": "sleep", "seconds": 0.4},
            {"name": "fs_watch_mutate", "action": "touch_file", "file": "written_via_api.txt", "content": "API_WRITE_WATCHED\n"},
            {"name": "fs_watch_event", "action": "wait_sse", "contains": ["filesystem.changed", "written_via_api.txt"], "timeout": 5.0},
            {"name": "fs_watch_del", "method": "DELETE", "path": "/api/experimental/fs/watch?location[directory]=${DIR_Q}", "body": {"path": "written_via_api.txt"}},
            {
                "name": "fs_find",
                "method": "GET",
                "path": "/api/fs/find?directory=${DIR_Q}&query=beta",
                "check_contains": ["beta.txt"],
                "check_fs_entries": {
                    "entries": [
                        {"path": "nested/beta.txt", "type": "file"},
                    ]
                },
            },
            {"name": "vcs_get", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}", "check_paths": ["location.directory", "data.provider", "data.branch.current", "data.branch.default"]},
            {"name": "vcs_base", "method": "GET", "path": "/api/vcs/base?directory=${DIR_Q}", "check_paths": ["location.directory", "data.name", "data.ref"]},
            {
                "name": "vcs_status",
                "method": "GET",
                "path": "/api/vcs/status?directory=${DIR_Q}",
                "check_contains": ["alpha.py"],
                "check_vcs_status_entries": [
                    {"file": "alpha.py", "status": "modified", "min_additions": 1, "min_deletions": 1}
                ],
            },
            {"name": "vcs_branch", "method": "GET", "path": "/api/vcs/branch?directory=${DIR_Q}", "check_paths": ["location.directory", "data"], "check_contains": ["feature-qa"]},
            {
                "name": "vcs_diff",
                "method": "GET",
                "path": "/api/vcs/diff?directory=${DIR_Q}&mode=working",
                "check_contains": ["alpha.py"],
                "check_diff_entries": [
                    {
                        "file": "alpha.py",
                        "status": "modified",
                        "min_additions": 1,
                        "min_deletions": 1,
                        "patch_contains": ["-VAL = 1", "+VAL = 2"],
                    }
                ],
            },
            {"name": "loc_get", "method": "GET", "path": "/api/location?directory=${DIR_Q}", "check_paths": ["directory", "project.directory", "project.canonical"]},
            {"name": "proj_list", "method": "GET", "path": "/api/project?directory=${DIR_Q}", "save": {"pid": "0.id"}},
            {"name": "proj_patch", "method": "PATCH", "path": "/api/project/${pid}", "body": {"name": "Renamed Project"}},
            {"name": "wt_create", "method": "POST", "path": "/api/worktree", "body": {"projectID": "${pid}", "name": "wt-verify"}, "save": {"wt_dir": "directory"}},
            {
                "name": "wt_list",
                "method": "GET",
                "path": "/api/worktree?projectID=${pid_Q}",
                "check_contains": ["wt-verify"],
                "check_records": [
                    {"match": {"directory": "${wt_dir}"}, "contains": {"directory": "wt-verify"}},
                ],
            },
            {"name": "wt_refresh", "method": "POST", "path": "/api/worktree/refresh", "body": {"projectID": "${pid}"}},
            {"name": "wt_remove_invalid", "method": "DELETE", "path": "/api/worktree", "body": {"directory": "${wt_dir}"}},
            {"name": "wt_remove", "method": "DELETE", "path": "/api/worktree", "body": {"projectID": "${pid}", "directory": "${wt_dir}", "force": True}},
            {"name": "wt_list_after_del", "method": "GET", "path": "/api/worktree?projectID=${pid_Q}", "check_not_contains": ["wt-verify"]},
        ],
    })
    add({
        "id": "vcs_init_non_git_repo",
        "family": "fs_vcs_worktree_api",
        "kind": "server_api",
        "git_init": False,
        "check_git_repo": True,
        "files": {"plain.txt": "not yet git\n"},
        "steps": [
            {"name": "vcs_before", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}", "check_body": True},
            {"name": "vcs_init", "method": "POST", "path": "/api/vcs/init?directory=${DIR_Q}", "body": {}},
            {"name": "vcs_after", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}", "check_body": True},
        ],
    })
    add({
        "id": "cli_run_in_new_worktree",
        "family": "fs_vcs_worktree_api",
        "kind": "agent_run",
        "commit_config": True,
        "check_git_worktrees_min": 2,
        "files": {"wt.txt": "hello\n"},
        "check_files": ["wt.txt"],
        "check_worktree_files": ["wt.txt"],
        "check_llm_request_contains": ["Run in worktree"],
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--worktree", "cli-wt-test", "--model", "mock/mock-1", "Run in worktree"], "stdout_contains": ["WT_RUN_OK"]},
        ],
        "llm_script": {
            "title_text": "WT run",
            "steps": [{"tool_calls": [{"id": "wt_ed", "name": "edit", "arguments": {"path": "wt.txt", "oldString": "hello", "newString": "edited_in_wt"}}]}],
            "final_text": "WT_RUN_OK",
        },
    })

    # =========================================================================
    # Family 11: pty_and_shell_api (2 cases)
    # =========================================================================
    add({
        "id": "pty_and_shell_lifecycle",
        "family": "pty_and_shell_api",
        "kind": "server_api",
        "steps": [
            {"name": "shell_create", "method": "POST", "path": "/api/shell?directory=${DIR_Q}", "body": {"command": "echo API_SHELL_77"}, "save": {"sh_id": "data.id"}},
            {"name": "wait_sh", "action": "sleep", "seconds": 0.5},
            {"name": "shell_list", "method": "GET", "path": "/api/shell?directory=${DIR_Q}", "check_paths": ["location.directory", "data"]},
            {"name": "shell_get", "method": "GET", "path": "/api/shell/${sh_id}?directory=${DIR_Q}", "check_paths": ["data.command"], "check_exact_paths": {"data.id": "${sh_id}"}, "check_contains": ["API_SHELL_77"]},
            {"name": "shell_out", "method": "GET", "path": "/api/shell/${sh_id}/output?directory=${DIR_Q}", "check_contains": ["API_SHELL_77"]},
            {"name": "shell_del", "method": "DELETE", "path": "/api/shell/${sh_id}?directory=${DIR_Q}"},
            {"name": "pty_list", "method": "GET", "path": "/api/pty?directory=${DIR_Q}", "check_body": True},
            {"name": "pty_create", "method": "POST", "path": "/api/pty?directory=${DIR_Q}", "body": {"command": "/bin/sh", "args": [], "title": "test-pty"}, "save": {"pty_id": "data.id"}},
            {"name": "pty_get", "method": "GET", "path": "/api/pty/${pty_id}?directory=${DIR_Q}", "check_paths": ["data.title"], "check_exact_paths": {"data.id": "${pty_id}"}, "check_contains": ["test-pty"]},
            {"name": "pty_update", "method": "PUT", "path": "/api/pty/${pty_id}?directory=${DIR_Q}", "body": {"title": "renamed-pty", "size": {"rows": 30, "cols": 100}}},
            {"name": "pty_tok_bad", "method": "POST", "path": "/api/pty/${pty_id}/connect-token?directory=${DIR_Q}"},
            {"name": "pty_tok", "method": "POST", "path": "/api/pty/${pty_id}/connect-token?directory=${DIR_Q}", "headers": {"x-opencode-ticket": "1"}, "save": {"ptok": "data.ticket"}},
            {"name": "pty_ws", "action": "ws_pty", "path": "/api/pty/${pty_id}/connect?directory=${DIR_Q}&ticket=${ptok_Q}", "send": "stty size; printf 'RES_%d\\n' $((19*23))\n", "expect_contains": ["30 100", "RES_437"]},
            {"name": "pty_del", "method": "DELETE", "path": "/api/pty/${pty_id}?directory=${DIR_Q}"},
        ],
    })
    add({
        "id": "persistent_pty_session_terminal_api",
        "family": "pty_and_shell_api",
        "kind": "server_api",
        "steps": [
            {"name": "create_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Term Session"}, "save": {"sid": "data.id"}},
            {"name": "term_list0", "method": "GET", "path": "/api/experimental/session/${sid}/terminal?directory=${DIR_Q}", "check_body": True},
            {"name": "term_read0", "method": "GET", "path": "/api/experimental/session/${sid}/terminal/read?directory=${DIR_Q}", "check_body": True},
            {"name": "term_create", "method": "POST", "path": "/api/experimental/session/${sid}/terminal?directory=${DIR_Q}", "body": {"command": "/bin/sh", "args": [], "title": "pterm", "env": {}}, "save": {"pid": "data.id"}},
            {
                "name": "term_list1",
                "method": "GET",
                "path": "/api/experimental/session/${sid}/terminal?directory=${DIR_Q}",
                "check_contains": ["${pid}"],
                "check_records": [
                    {"match": {"id": "${pid}", "title": "pterm"}, "nonempty": ["command", "status"]},
                ],
            },
            {"name": "term_get", "method": "GET", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}", "check_exact_paths": {"data.id": "${pid}"}, "check_contains": ["pterm"]},
            {"name": "term_tok", "method": "POST", "path": "/api/experimental/persistent-pty/${pid}/connect-token?directory=${DIR_Q}", "headers": {"x-opencode-ticket": "1"}, "save": {"ptok": "data.ticket"}},
            {"name": "term_ws", "action": "ws_pty", "path": "/api/experimental/persistent-pty/${pid}/connect?directory=${DIR_Q}&ticket=${ptok_Q}", "send": "PPTY_VAR=323; echo PPTY_1_$PPTY_VAR\n", "expect_contains": ["PPTY_1_323"]},
            {"name": "term_resize", "method": "PUT", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}", "body": {"size": {"cols": 107, "rows": 31}}},
            {"name": "term_tok2", "method": "POST", "path": "/api/experimental/persistent-pty/${pid}/connect-token?directory=${DIR_Q}", "headers": {"x-opencode-ticket": "1"}, "save": {"ptok2": "data.ticket"}},
            {"name": "term_ws2", "action": "ws_pty", "path": "/api/experimental/persistent-pty/${pid}/connect?directory=${DIR_Q}&ticket=${ptok2_Q}", "send": "stty size; echo PPTY_2_$PPTY_VAR\n", "expect_contains": ["31 107", "PPTY_2_323"]},
            {"name": "term_snap", "method": "GET", "path": "/api/experimental/persistent-pty/${pid}/snapshot?directory=${DIR_Q}", "check_contains": ["PPTY_2_323"]},
            {"name": "term_del", "method": "DELETE", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}"},
            {"name": "term_get_after_del", "method": "GET", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}"},
        ],
    })

    # =========================================================================
    # Family 12: mcp_client_integration (3 cases)
    # =========================================================================
    add({
        "id": "mcp_stdio_list_resources_and_tool_call",
        "family": "mcp_client_integration",
        "kind": "agent_run",
        "enable_stdio_mcp": True,
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Call calc MCP tools"], "stdout_contains": ["MCP_STDIO_DONE"]},
        ],
        "llm_script": {
            "title_text": "MCP Stdio",
            "steps": [
                {"tool_calls": [
                    {"id": "mcp_add", "match_tool_suffix": "add_numbers", "name": "calc_add_numbers", "arguments": {"a": 19, "b": 23}},
                    {"id": "mcp_err", "match_tool_suffix": "fail_tool", "name": "calc_fail_tool", "arguments": {}},
                ]},
            ],
            "final_text": "MCP_STDIO_DONE",
        },
    })
    add({
        "id": "mcp_http_tool_call_in_agent_loop",
        "family": "mcp_client_integration",
        "kind": "server_api",
        "enable_http_mcp": True,
        "enable_sse_mcp": True,
        "llm_script": {
            "title_text": "MCP HTTP & SSE",
            "prompt_rules": [
                {
                    "contains": "SSE_MCP_MUL",
                    "match_last_user": True,
                    "tool_call_id": "mcp_sse_mul",
                    "before_tool": {"tool_calls": [{"id": "mcp_sse_mul", "name": "sse_calc_multiply_numbers", "arguments": {"x": 5, "y": 11}}]},
                    "response": {"text": "SSE_MCP_55_OK"},
                },
                {
                    "contains": "RECONNECT_MUL",
                    "match_last_user": True,
                    "tool_call_id": "mcp_mul2",
                    "before_tool": {"tool_calls": [{"id": "mcp_mul2", "name": "remote_calc_multiply_numbers", "arguments": {"x": 8, "y": 9}}]},
                    "response": {"text": "HTTP_MCP_RECONN_72_OK"},
                },
                {
                    "contains": "product=42",
                    "response": {"text": "HTTP_MCP_42_OK"},
                },
            ],
            "steps": [
                {"tool_calls": [
                    {"id": "mcp_mul", "name": "remote_calc_multiply_numbers", "arguments": {"x": 6, "y": 7}},
                ]},
            ],
            "final_text": "HTTP_MCP_MISSED",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "HTTP+SSE MCP Run"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Multiply 6 and 7 via remote HTTP MCP", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "mcp_status",
                "method": "GET",
                "path": "/api/mcp?directory=${DIR_Q}",
                "check_contains": ["remote_calc", "sse_calc"],
                "check_mcp_servers": {
                    "required": [
                        {"name": "remote_calc", "status": "connected"},
                        {"name": "sse_calc", "status": "connected"},
                    ]
                },
            },
            {"name": "mcp_disconn", "method": "POST", "path": "/api/experimental/mcp/remote_calc/disconnect?directory=${DIR_Q}", "body": {}},
            {"name": "mcp_reconn", "method": "POST", "path": "/api/experimental/mcp/remote_calc/connect?directory=${DIR_Q}", "body": {}},
            {"name": "mcp_sse_disconn", "method": "POST", "path": "/api/experimental/mcp/sse_calc/disconnect?directory=${DIR_Q}", "body": {}},
            {"name": "mcp_sse_reconn", "method": "POST", "path": "/api/experimental/mcp/sse_calc/connect?directory=${DIR_Q}", "body": {}},
            {"name": "prompt2", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "RECONNECT_MUL 8 and 9", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait2", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "prompt3", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "SSE_MCP_MUL 5 and 11", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait3", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 6,
                    "ordered_turns": [
                        {"type": "user", "contains": "Multiply 6 and 7"},
                        {"type": "assistant", "contains": "HTTP_MCP_42_OK"},
                        {"type": "user", "contains": "RECONNECT_MUL 8 and 9"},
                        {"type": "assistant", "contains": "HTTP_MCP_RECONN_72_OK"},
                        {"type": "user", "contains": "SSE_MCP_MUL 5 and 11"},
                        {"type": "assistant", "contains": "SSE_MCP_55_OK"},
                    ],
                    "required_tools": [
                        {
                            "name_contains": "multiply_numbers",
                            "status": "completed",
                            "output_contains": "product=42",
                            "after_user": "Multiply 6 and 7",
                            "until_assistant": "HTTP_MCP_42_OK",
                        },
                        {
                            "name_contains": "multiply_numbers",
                            "status": "completed",
                            "output_contains": "product=72",
                            "after_user": "RECONNECT_MUL 8 and 9",
                            "until_assistant": "HTTP_MCP_RECONN_72_OK",
                        },
                        {
                            "name_contains": "multiply_numbers",
                            "status": "completed",
                            "output_contains": "product=55",
                            "after_user": "SSE_MCP_MUL 5 and 11",
                            "until_assistant": "SSE_MCP_55_OK",
                        },
                    ],
                },
            },
        ],
    })
    add({
        "id": "mcp_server_api_dynamic_add_remove",
        "family": "mcp_client_integration",
        "kind": "server_api",
        "enable_stdio_mcp": True,
        "enable_http_mcp": True,
        "steps": [
            {"name": "warmup", "action": "sleep", "seconds": 0.4},
            {"name": "mcp_list", "method": "GET", "path": "/api/mcp?location[directory]=${DIR_Q}", "check_paths": ["location.directory"], "check_mcp_servers": {"required": []}},
            {"name": "mcp_put", "method": "PUT", "path": "/api/experimental/mcp/dyn_calc?location[directory]=${DIR_Q}", "body": {"config": {"type": "local", "command": ["python3", "${STDIO_MCP}"], "codemode": False}}},
            {"name": "mcp_put_http", "method": "PUT", "path": "/api/experimental/mcp/dyn_http?location[directory]=${DIR_Q}", "body": {"config": {"type": "remote", "url": "http://127.0.0.1:${HTTP_MCP_PORT}/mcp", "codemode": False}}},
            {"name": "mcp_conn_calc", "method": "POST", "path": "/api/experimental/mcp/dyn_calc/connect?location[directory]=${DIR_Q}", "body": {}},
            {"name": "mcp_conn_http", "method": "POST", "path": "/api/experimental/mcp/dyn_http/connect?location[directory]=${DIR_Q}", "body": {}},
            {
                "name": "mcp_list_after_put",
                "method": "GET",
                "path": "/api/mcp?location[directory]=${DIR_Q}",
                "check_contains": ["dyn_calc", "dyn_http", "connected"],
                "check_mcp_servers": {
                    "required": [
                        {"name": "dyn_calc", "status": "connected"},
                        {"name": "dyn_http", "status": "connected"},
                    ]
                },
            },
            {
                "name": "mcp_res",
                "method": "GET",
                "path": "/api/mcp/resource?location[directory]=${DIR_Q}",
                "check_contains": ["dyn_calc", "calc://constants/pi", "dyn_http", "http-mcp://info/version"],
                "check_mcp_resources": {
                    "required": [
                        {"server": "dyn_calc", "uri": "calc://constants/pi", "name": "pi", "mimeType": "text/plain"},
                        {"server": "dyn_http", "uri": "http-mcp://info/version", "name": "version", "mimeType": "text/plain"},
                    ]
                },
            },
            {"name": "mcp_disconn", "method": "POST", "path": "/api/experimental/mcp/dyn_calc/disconnect?location[directory]=${DIR_Q}", "body": {}},
            {
                "name": "mcp_res_after_disconn",
                "method": "GET",
                "path": "/api/mcp/resource?location[directory]=${DIR_Q}",
                "check_contains": ["dyn_http", "http-mcp://info/version"],
                "check_not_contains": ["dyn_calc"],
                "check_mcp_resources": {
                    "required": [
                        {"server": "dyn_http", "uri": "http-mcp://info/version", "name": "version", "mimeType": "text/plain"},
                    ],
                    "absent_servers": ["dyn_calc"],
                },
            },
            {"name": "mcp_reconn", "method": "POST", "path": "/api/experimental/mcp/dyn_calc/connect?location[directory]=${DIR_Q}", "body": {}},
            {
                "name": "mcp_list_after_reconn",
                "method": "GET",
                "path": "/api/mcp?location[directory]=${DIR_Q}",
                "check_contains": ["dyn_calc", "connected"],
                "check_mcp_servers": {
                    "required": [
                        {"name": "dyn_calc", "status": "connected"},
                        {"name": "dyn_http", "status": "connected"},
                    ]
                },
            },
            {
                "name": "mcp_res_after_reconn",
                "method": "GET",
                "path": "/api/mcp/resource?location[directory]=${DIR_Q}",
                "check_contains": ["dyn_calc", "calc://constants/pi", "dyn_http", "http-mcp://info/version"],
                "check_mcp_resources": {
                    "required": [
                        {"server": "dyn_calc", "uri": "calc://constants/pi", "name": "pi", "mimeType": "text/plain"},
                        {"server": "dyn_http", "uri": "http-mcp://info/version", "name": "version", "mimeType": "text/plain"},
                    ]
                },
            },
            {"name": "mcp_del", "method": "DELETE", "path": "/api/experimental/mcp/dyn_calc?location[directory]=${DIR_Q}"},
            {"name": "mcp_del_http", "method": "DELETE", "path": "/api/experimental/mcp/dyn_http?location[directory]=${DIR_Q}"},
            {
                "name": "mcp_list_after_del",
                "method": "GET",
                "path": "/api/mcp?location[directory]=${DIR_Q}",
                "check_contains": ["calc", "remote_calc"],
                "check_not_contains": ["dyn_calc", "dyn_http"],
                "check_mcp_servers": {
                    "required": [
                        {"name": "calc"},
                        {"name": "remote_calc"},
                    ],
                    "absent_names": ["dyn_calc", "dyn_http"],
                },
            },
            {
                "name": "mcp_res_after_del",
                "method": "GET",
                "path": "/api/mcp/resource?location[directory]=${DIR_Q}",
                "check_contains": ["calc://constants/pi"],
                "check_not_contains": ["dyn_calc", "dyn_http"],
                "check_mcp_resources": {
                    "required": [
                        {"server": "calc", "uri": "calc://constants/pi", "name": "pi", "mimeType": "text/plain"},
                    ],
                    "absent_servers": ["dyn_calc", "dyn_http"],
                },
            },
        ],
    })

    # =========================================================================
    # Family 13: acp_jsonrpc_protocol (2 cases)
    # =========================================================================
    add({
        "id": "acp_initialize_new_prompt_fork_delete",
        "family": "acp_jsonrpc_protocol",
        "kind": "acp",
        "files": {"acp_test.txt": "hello acp\n"},
        "llm_script": {
            "title_text": "ACP Session",
            "steps": [
                {"tool_calls": [{"id": "acp_r1", "name": "read", "arguments": {"path": "${WORK}/acp_test.txt"}}]},
            ],
            "final_text": "ACP_PROMPT_COMPLETE",
        },
        "messages": [
            {
                "request": {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                "check_paths": ["protocolVersion", "agentInfo.name", "agentCapabilities.loadSession"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "${WORK}", "mcpServers": []}},
                "save": {"acp_sid": "sessionId"},
                "check_config_values": ["model", "mode"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "${acp_sid}", "prompt": [{"type": "text", "text": "Read acp_test.txt"}]}},
                "check_paths": ["stopReason"],
                "check_notifications": True,
                "expect_notif_session_id": "${acp_sid}",
                "expect_tool_lifecycle": {
                    "tool_name": "read",
                    "path_contains": "acp_test.txt",
                    "result_contains": "hello acp",
                    "reply_contains": "ACP_PROMPT_COMPLETE",
                },
                "wait": 20.0,
            },
            {
                "request": {"jsonrpc": "2.0", "id": 4, "method": "session/list", "params": {"cwd": "${WORK}"}},
                "check_session_id_in_list": "${acp_sid}",
            },
            {
                "request": {"jsonrpc": "2.0", "id": 5, "method": "session/load", "params": {"sessionId": "${acp_sid}", "cwd": "${WORK}", "mcpServers": []}},
                "check_notifications": True,
                "expect_notif_session_id": "${acp_sid}",
                "expect_load_history": {
                    "user_contains": "Read acp_test.txt",
                    "result_contains": "hello acp",
                    "assistant_contains": "ACP_PROMPT_COMPLETE",
                },
            },
            {
                "request": {"jsonrpc": "2.0", "id": 6, "method": "session/fork", "params": {"sessionId": "${acp_sid}", "cwd": "${WORK}"}},
                "save": {"acp_fk": "sessionId"},
                "check_distinct_from": [["${acp_fk}", "${acp_sid}"]],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 7, "method": "session/list", "params": {"cwd": "${WORK}"}},
                "check_session_id_in_list": "${acp_fk}",
            },
            {
                "request": {"jsonrpc": "2.0", "id": 8, "method": "session/delete", "params": {"sessionId": "${acp_fk}"}},
            },
            {
                "request": {"jsonrpc": "2.0", "id": 9, "method": "session/list", "params": {"cwd": "${WORK}"}},
                "check_session_id_in_list": "${acp_sid}",
                "check_session_id_absent_in_list": "${acp_fk}",
            },
        ],
        "check_llm_request_contains": ["hello acp"],
    })
    add({
        "id": "acp_config_resume_and_cancel",
        "family": "acp_jsonrpc_protocol",
        "kind": "acp",
        "llm_script": {
            "title_text": "ACP Controls",
            "prompt_rules": [
                {
                    "contains": "ACP_SLOW_CANCEL",
                    "match_last_user": True,
                    "response": {"chunks": ["ACP_C1 ", "ACP_C2 ", "ACP_C3 ", "ACP_C4 ", "ACP_C5 "], "chunk_delay_s": 0.45},
                },
                {
                    "contains": "ACP_AFTER_CANCEL",
                    "match_last_user": True,
                    "response": {"text": "ACP_RECOVERED_OK"},
                },
            ],
            "final_text": "ACP_FALLBACK",
        },
        "messages": [
            {
                "request": {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}},
                "check_paths": ["protocolVersion", "agentCapabilities.sessionCapabilities.resume"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "${WORK}", "mcpServers": []}},
                "save": {"acp_sid": "sessionId"},
            },
            {
                "request": {"jsonrpc": "2.0", "id": 3, "method": "session/set_config_option", "params": {"sessionId": "${acp_sid}", "configId": "mode", "value": "plan"}},
                "check_config_values": ["mode"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 4, "method": "session/set_config_option", "params": {"sessionId": "${acp_sid}", "configId": "model", "value": "mock/mock-fast"}},
                "check_config_values": ["model"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 5, "method": "session/resume", "params": {"sessionId": "${acp_sid}", "cwd": "${WORK}", "mcpServers": []}},
                "check_config_values": ["mode", "model"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 6, "method": "session/prompt", "params": {"sessionId": "${acp_sid}", "prompt": [{"type": "text", "text": "ACP_SLOW_CANCEL"}]}},
                "cancel_on_notif_contains": "ACP_C1",
                "cancel_after_s": 1.2,
                "cancel_session_id": "${acp_sid}",
                "check_paths": ["stopReason"],
                "expect_notif_contains": ["ACP_C1"],
                "expect_notif_absent": ["ACP_C5"],
                "wait": 15.0,
            },
            {
                "request": {"jsonrpc": "2.0", "id": 7, "method": "session/prompt", "params": {"sessionId": "${acp_sid}", "prompt": [{"type": "text", "text": "ACP_AFTER_CANCEL"}]}},
                "check_notifications": True,
                "expect_notif_session_id": "${acp_sid}",
                "expect_notif_contains": ["ACP_RECOVERED_OK"],
                "wait": 15.0,
            },
        ],
        "check_llm_request_contains": ["ACP_SLOW_CANCEL", "ACP_AFTER_CANCEL"],
        "check_llm_model": "mock-fast",
    })

    # =========================================================================
    # Family 14: persistence_blobs_jobs (2 cases)
    # =========================================================================
    add({
        "id": "persistence_restart_sigterm_and_sigkill",
        "family": "persistence_blobs_jobs",
        "kind": "server_api",
        "check_sqlite_db": True,
        "check_sqlite_restore": {
            "path": "/api/session/${sid}/message?directory=${DIR_Q}",
            "check_message_records": {
                "min_turns": 2,
                "ordered_turns": [
                    {"type": "user", "contains": "Persist this"},
                    {"type": "assistant", "contains": "PERSIST_OK"},
                ],
                "forbidden_text": ["FORK_ONLY_TURN_77", "FORK_ONLY_REPLY_77"],
            },
        },
        "llm_script": {
            "title_text": "Persist Me",
            "prompt_rules": [
                {"contains": "FORK_ONLY_TURN_77", "match_last_user": True, "response": {"text": "FORK_ONLY_REPLY_77"}},
            ],
            "final_text": "PERSIST_OK",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Durable Session"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Persist this", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait1", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "fork", "method": "POST", "path": "/api/session/${sid}/fork?directory=${DIR_Q}", "body": {}, "save": {"fk": "data.id"}, "check_distinct_from": [["${fk}", "${sid}"]]},
            {"name": "prompt_fk", "method": "POST", "path": "/api/session/${fk}/prompt?directory=${DIR_Q}", "body": {"text": "FORK_ONLY_TURN_77", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_fk", "method": "POST", "path": "/api/experimental/session/${fk}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "restart_term", "action": "restart", "sigkill": False},
            {"name": "after_term_get", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"], "check_exact_paths": {"data.id": "${sid}"}},
            {
                "name": "after_term_msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Persist this"},
                        {"type": "assistant", "contains": "PERSIST_OK"},
                    ],
                    "forbidden_text": ["FORK_ONLY_TURN_77", "FORK_ONLY_REPLY_77"],
                },
            },
            {"name": "after_term_fk", "method": "GET", "path": "/api/session/${fk}?directory=${DIR_Q}", "check_exact_paths": {"data.id": "${fk}"}},
            {
                "name": "after_term_fk_msgs",
                "method": "GET",
                "path": "/api/session/${fk}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 4,
                    "ordered_turns": [
                        {"type": "user", "contains": "Persist this"},
                        {"type": "assistant", "contains": "PERSIST_OK"},
                        {"type": "user", "contains": "FORK_ONLY_TURN_77"},
                        {"type": "assistant", "contains": "FORK_ONLY_REPLY_77"},
                    ],
                },
            },
            {"name": "restart_kill", "action": "restart", "sigkill": True},
            {
                "name": "after_kill_list",
                "method": "GET",
                "path": "/api/session?directory=${DIR_Q}",
                "check_session_list_records": {
                    "require": [
                        {"id": "${sid}", "title": "Durable Session"},
                        {"id": "${fk}"},
                    ],
                },
            },
            {
                "name": "after_kill_msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Persist this"},
                        {"type": "assistant", "contains": "PERSIST_OK"},
                    ],
                    "forbidden_text": ["FORK_ONLY_TURN_77", "FORK_ONLY_REPLY_77"],
                },
            },
            {
                "name": "after_kill_fk_msgs",
                "method": "GET",
                "path": "/api/session/${fk}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 4,
                    "ordered_turns": [
                        {"type": "user", "contains": "Persist this"},
                        {"type": "assistant", "contains": "PERSIST_OK"},
                        {"type": "user", "contains": "FORK_ONLY_TURN_77"},
                        {"type": "assistant", "contains": "FORK_ONLY_REPLY_77"},
                    ],
                },
            },
        ],
    })
    add({
        "id": "experimental_blobs_automations_jobs_creds",
        "family": "persistence_blobs_jobs",
        "kind": "server_api",
        "config_overrides": {"experimental": {"env_secrets": True, "artifacts": True}},
        "steps": [
            {"name": "blobs_list0", "method": "GET", "path": "/api/experimental/blob?directory=${DIR_Q}", "check_body": True},
            {"name": "blob_create", "method": "POST", "path": "/api/experimental/blob?name=sample.txt", "raw_body": "HELLO_BLOB_CONTENT_0123456789", "headers": {"Content-Type": "text/plain"}, "save": {"bid": "data.id"}},
            {"name": "blob_get", "method": "GET", "path": "/api/experimental/blob/${bid}", "check_contains": ["sample.txt"]},
            {"name": "blob_content", "method": "GET", "path": "/api/experimental/blob/${bid}/content", "check_media_type": "text/plain", "check_exact_body": "HELLO_BLOB_CONTENT_0123456789", "raw_response": True},
            {"name": "blob_range", "method": "GET", "path": "/api/experimental/blob/${bid}/content", "headers": {"Range": "bytes=0-4"}, "check_body": True, "check_header_values": {"content-range": "bytes 0-4/29"}},
            {"name": "blob_patch", "method": "PATCH", "path": "/api/experimental/blob/${bid}", "body": {"name": "renamed.txt", "metadata": {"tag": "v1"}}, "check_paths": ["data.name", "data.metadata.tag"]},
            {"name": "blob_get2", "method": "GET", "path": "/api/experimental/blob/${bid}", "check_paths": ["data.name", "data.metadata.tag"]},
            {"name": "blob_del", "method": "DELETE", "path": "/api/experimental/blob/${bid}"},
            {"name": "blob_get_after_del", "method": "GET", "path": "/api/experimental/blob/${bid}"},
            {
                "name": "art_prov",
                "method": "GET",
                "path": "/api/experimental/artifacts/providers?location[directory]=${DIR_Q}",
                "check_contains": ["local"],
                "check_records": [
                    {"match": {"id": "local"}, "nonempty": ["name"]},
                ],
            },
            {"name": "art_create", "method": "POST", "path": "/api/experimental/artifacts?location[directory]=${DIR_Q}", "body": {"title": "Verify Artifact", "files": {"index.html": "<h1>ArtifactOK</h1>"}, "entry": "index.html"}, "save": {"art_id": "data.id"}},
            {"name": "art_get", "method": "GET", "path": "/api/experimental/artifacts/${art_id}?location[directory]=${DIR_Q}", "check_contains": ["Verify Artifact"]},
            {"name": "art_view", "method": "GET", "path": "/api/experimental/artifacts/${art_id}/view/index.html?location[directory]=${DIR_Q}", "check_media_type": "text/html", "check_html_visible_text": ["ArtifactOK"], "raw_response": True},
            {"name": "art_del", "method": "DELETE", "path": "/api/experimental/artifacts/${art_id}?location[directory]=${DIR_Q}"},
            {"name": "art_get_after_del", "method": "GET", "path": "/api/experimental/artifacts/${art_id}?location[directory]=${DIR_Q}"},
            {"name": "space_write", "method": "POST", "path": "/api/experimental/space/write", "body": {"changes": [{"space": "verify_ns", "key": "k1", "value": "SPACE_VAL_42"}]}},
            {"name": "space_sync", "method": "POST", "path": "/api/experimental/space/sync", "body": {"spaces": [{"space": "verify_ns"}]}, "check_contains": ["k1", "SPACE_VAL_42"]},
            {"name": "space_reset", "method": "POST", "path": "/api/experimental/space/reset", "body": {}},
            {"name": "rpc_call_missing", "method": "POST", "path": "/api/rpc/nonexistent/ping?location[directory]=${DIR_Q}", "body": {"input": {}}, "check_contains": ["rpc.unavailable"]},
            {"name": "sec_put", "method": "PUT", "path": "/api/experimental/secret?directory=${DIR_Q}", "body": {"name": "VERIFY_ENV_SECRET", "value": "top-secret-42", "scope": "global"}},
            {
                "name": "sec_list",
                "method": "GET",
                "path": "/api/experimental/secret?directory=${DIR_Q}",
                "check_contains": ["VERIFY_ENV_SECRET"],
                "check_records": [
                    {"match": {"name": "VERIFY_ENV_SECRET", "scope": "global"}, "nonempty": ["id"]},
                ],
            },
            {"name": "sec_del", "method": "DELETE", "path": "/api/experimental/secret?directory=${DIR_Q}&name=VERIFY_ENV_SECRET&scope=global"},
            {"name": "sec_list_after_del", "method": "GET", "path": "/api/experimental/secret?directory=${DIR_Q}", "check_not_contains": ["VERIFY_ENV_SECRET"]},
            {"name": "auto_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Automation Host"}, "save": {"auto_sid": "data.id"}},
            {"name": "auto_create", "method": "POST", "path": "/api/experimental/automation", "body": {"sessionID": "${auto_sid}", "name": "hourly-check", "trigger": {"type": "cron", "cron": "0 9 * * 1-5"}, "action": {"type": "shell", "command": "echo auto_ok"}}, "save": {"aid": "data.id"}},
            {
                "name": "auto_list",
                "method": "GET",
                "path": "/api/experimental/automation?directory=${DIR_Q}",
                "check_contains": ["hourly-check"],
                "check_records": [
                    {"match": {"id": "${aid}", "name": "hourly-check", "status": "active"}, "nonempty": ["trigger", "action"]},
                ],
            },
            {"name": "auto_get", "method": "GET", "path": "/api/experimental/automation/${aid}", "check_paths": ["data.name", "data.status"]},
            {"name": "auto_pause", "method": "POST", "path": "/api/experimental/automation/${aid}/pause", "body": {}, "check_paths": ["data.status"]},
            {"name": "auto_get_paused", "method": "GET", "path": "/api/experimental/automation/${aid}", "check_paths": ["data.status"]},
            {"name": "auto_resume", "method": "POST", "path": "/api/experimental/automation/${aid}/resume", "body": {}, "check_paths": ["data.status"]},
            {"name": "auto_get_resumed", "method": "GET", "path": "/api/experimental/automation/${aid}", "check_paths": ["data.status"]},
            {"name": "auto_del", "method": "DELETE", "path": "/api/experimental/automation/${aid}"},
            {"name": "auto_get_after_del", "method": "GET", "path": "/api/experimental/automation/${aid}"},
            {"name": "jobs_list", "method": "GET", "path": "/api/experimental/job", "check_paths": ["data"]},
            {"name": "push_get", "method": "GET", "path": "/api/experimental/push", "check_body": True},
            {"name": "creds_list", "method": "GET", "path": "/api/credential", "check_paths": ["data"]},
            {"name": "cred_create", "method": "POST", "path": "/api/credential", "body": {"integrationID": "openai", "label": "local-test", "value": {"type": "key", "key": "sk-local-test"}}, "save": {"cid": "data.id"}},
            {"name": "cred_patch", "method": "PATCH", "path": "/api/credential/${cid}", "body": {"label": "local-test-renamed"}},
            {"name": "cred_act", "method": "POST", "path": "/api/credential/${cid}/activate", "body": {}},
            {
                "name": "cred_list2",
                "method": "GET",
                "path": "/api/credential",
                "check_paths": ["data.0.label", "data.0.active"],
                "check_contains": ["local-test-renamed"],
                "check_records": [
                    {"match": {"id": "${cid}", "label": "local-test-renamed", "active": True}},
                ],
            },
            {"name": "cred_del", "method": "DELETE", "path": "/api/credential/${cid}"},
            {"name": "cred_list_after_del", "method": "GET", "path": "/api/credential", "check_not_contains": ["${cid}", "local-test-renamed"]},
        ],
    })

    # =========================================================================
    # Family 15: tui_pty_deterministic (6 rich interactive cases — hits tui, merman, latex, dialogs!)
    # =========================================================================
    add({
        "id": "tui_home_render_and_keybinds",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "initial_has": ["Build", "Mock 1"],
        "initial_absent": ["Plan", "Switch agent"],
        "llm_script": {"title_text": "TUI Home", "final_text": "TUI_REPLY_OK"},
        "keystrokes": [
            {"send": "\\x1b[Z", "wait_text": "Plan", "capture_has": ["Plan"], "capture_absent": ["Build"]},
            {"send": "\\x1b[Z", "wait_text": "Build", "capture_has": ["Build"], "capture_absent": ["Plan"]},
            {"send": "/", "wait_text": "Switch agent", "capture_has": ["/agents", "Switch agent"]},
            {"send": "\\x1b", "wait": 0.4, "capture_absent": ["Switch agent"]},
        ],
        "expect_text": ["Build", "Plan", "Mock 1", "Switch agent"],
    })
    add({
        "id": "tui_slash_dialogs_models_sessions_themes_help",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "initial_has": ["Build", "Mock 1"],
        "initial_absent": ["Switch model", "Switch theme", "Press ctrl+p"],
        "llm_script": {"title_text": "TUI Dialogs", "final_text": "OK"},
        "keystrokes": [
            {"send": "/models", "wait_text": "Switch model", "capture_has": ["Switch model"]},
            {"send": "\\r", "wait": 0.5, "capture_has": ["Mock 1"]},
            {"send": "\\x1b", "wait": 0.4, "capture_absent": ["Switch model"]},
            {"send": "/themes", "wait_text": "Switch theme", "capture_has": ["Switch theme"]},
            {"send": "\\r", "wait": 0.5},
            {"send": "\\x1b", "wait": 0.4, "capture_absent": ["Switch theme"]},
            {"send": "/help", "wait_text": "Help", "capture_has": ["/help"]},
            {"send": "\\r", "wait_text": "Press ctrl+p", "capture_has": ["Press ctrl+p"]},
            {"send": "\\x1b", "wait": 0.4, "capture_absent": ["Press ctrl+p"]},
        ],
        "expect_text": ["Build", "Mock 1", "Switch model", "Switch theme", "Press ctrl+p"],
    })
    add({
        "id": "tui_prompt_tool_call_and_timeline",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "files": {"demo.py": "VAL = 1\n"},
        "config_overrides": {"permission": {"*": "allow"}},
        "llm_script": {
            "title_text": "TUI Tool Run",
            "steps": [
                {"reasoning": "Updating demo.py in TUI.", "tool_calls": [{"id": "tui_ed1", "name": "edit", "arguments": {"path": "${WORK}/demo.py", "oldString": "VAL = 1", "newString": "VAL = 2"}}]},
            ],
            "final_text": "Updated `demo.py` cleanly.\n```python\nVAL = 2\n```\n",
        },
        "keystrokes": [
            {"send": "Edit demo.py", "wait": 0.3},
            {"send": "\\r", "wait_text": "Updated", "check_files_after": ["demo.py"]},
            {"send": "/fork", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "\\r", "wait": 1.0},
            {"send": "/undo", "wait": 0.3},
            {"send": "\\r", "wait": 1.2, "check_files_after": ["demo.py"]},
            {"send": "\\x15", "wait": 0.25},
            {"send": "/redo", "wait": 0.3},
            {"send": "\\r", "wait": 1.2, "check_files_after": ["demo.py"], "check_llm_no_new_requests": True},
            {"send": "/stats", "wait": 0.3},
            {"send": "\\r", "wait_text": "best streak", "capture_has": ["opencode / stats", "tokens", "best streak", "active days", "sessions"]},
            {"send": "\\x1b", "wait": 0.4, "capture_absent": ["opencode / stats", "best streak"], "capture_has": ["Updated demo.py"]},
        ],
        "require_prompt_response": True,
        "expected_prompt_text": "Edit demo.py",
        "post_submit_expect_text": ["Updated"],
        "expect_text": ["demo.py", "Updated"],
        "check_files": ["demo.py"],
        "verify_sessions_min": 2,
        "verify_session_messages_turns": [
            {"type": "user", "contains": "Edit demo.py"},
            {"type": "assistant", "contains": "Updated"},
        ],
        "verify_session_messages_contain": ["Edit demo.py", "Updated"],
    })
    add({
        "id": "tui_standalone_startup_and_prompt",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "standalone": True,
        "use_tmux": True,
        "ready_text": "Build",
        "files": {"solo.py": "A = 1\n"},
        "config_overrides": {"permission": {"*": "allow"}},
        "llm_script": {
            "title_text": "Standalone TUI",
            "steps": [
                {"tool_calls": [{"id": "solo_ed1", "name": "edit", "arguments": {"path": "${WORK}/solo.py", "oldString": "A = 1", "newString": "A = 99"}}]},
            ],
            "final_text": "STANDALONE_TUI_DONE",
        },
        "keystrokes": [
            {"send": "Update solo.py", "wait": 0.3},
            {"send": "\\r", "wait_text": "STANDALONE_TUI_DONE"},
        ],
        "require_prompt_response": True,
        "expected_prompt_text": "Update solo.py",
        "post_submit_expect_text": ["STANDALONE_TUI_DONE"],
        "expect_text": ["Build", "STANDALONE_TUI_DONE"],
        "check_files": ["solo.py"],
    })
    add({
        "id": "tui_incremental_streaming",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "llm_script": {
            "title_text": "TUI Stream",
            "prompt_rules": [
                {
                    "contains": "STREAM_TUI_NOW",
                    "response": {
                        "chunks": ["TUI_STREAM_FIRST_71 ", "TUI_STREAM_SECOND_82"],
                        "gate_after_first": True,
                    },
                }
            ],
            "final_text": "FALLBACK",
        },
        "keystrokes": [
            {"send": "STREAM_TUI_NOW", "wait": 0.3},
            {"send": "\\r", "wait": 0.2},
        ],
        "require_prompt_response": True,
        "expected_prompt_text": "STREAM_TUI_NOW",
        "post_submit_expect_text": ["TUI_STREAM_FIRST_71", "TUI_STREAM_SECOND_82"],
        "gated_stream": {"first": "TUI_STREAM_FIRST_71", "second": "TUI_STREAM_SECOND_82"},
        "expect_text": ["TUI_STREAM_FIRST_71", "TUI_STREAM_SECOND_82"],
    })
    add({
        "id": "tui_prompt_mermaid_all_diagrams_and_latex",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "llm_script": {
            "title_text": "TUI Rich Render",
            "final_text": (
                "Inline math: $E = mc^2$ and $\\alpha + \\beta = \\gamma$.\n\n"
                "$$\\int_0^\\infty e^{-x^2} dx = \\frac{\\sqrt{\\pi}}{2}$$\n\n"
                "```mermaid\nflowchart TD\n  A[Start] --> B{Check}\n  B -->|Yes| C[Done]\n  B -->|No| A\n```\n\n"
                "```mermaid\nsequenceDiagram\n  Client->>Server: POST /api/session\n  Server-->>Client: 200 OK\n```\n\n"
                "```mermaid\nclassDiagram\n  class Session {\n    +id: string\n    +fork()\n  }\n```\n\n"
                "```mermaid\nstateDiagram-v2\n  [*] --> Idle\n  Idle --> Running\n  Running --> [*]\n```\n\n"
                "```mermaid\npie title Coverage\n  \"Core\" : 70\n  \"TUI\" : 30\n```\n"
            ),
        },
        "keystrokes": [
            {"send": "Render all diagrams and math", "wait": 0.3},
            {"send": "\\r", "wait_text": "Done"},
        ],
        "require_prompt_response": True,
        "expected_prompt_text": "Render all diagrams and math",
        "post_submit_expect_text": ["Done"],
        "expect_text": ["Done"],
        "verify_sessions_min": 1,
        "verify_session_messages_turns": [
            {"type": "user", "contains": "Render all diagrams and math"},
            {"type": "assistant", "contains_all": ["flowchart", "sequenceDiagram"]},
        ],
        "verify_session_messages_contain": ["flowchart", "sequenceDiagram"],
    })
    add({
        "id": "tui_session_switch_and_diff",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "files": {"diff_target.py": "OLD_VAL = 10\n"},
        "config_overrides": {"permission": {"*": "allow"}},
        "llm_script": {
            "title_text": "Seeded TUI",
            "prompt_rules": [
                {
                    "contains": "SEED_ALPHA_EDIT",
                    "tool_call_id": "seed_ed1",
                    "before_tool": {"tool_calls": [{"id": "seed_ed1", "name": "edit", "arguments": {"path": "${WORK}/diff_target.py", "oldString": "OLD_VAL = 10", "newString": "NEW_VAL = 42"}}]},
                    "response": {"text": "ALPHA_TIMELINE_REPLY_88"},
                },
                {
                    "contains": "SEED_BETA_CHAT",
                    "response": {"text": "BETA_TIMELINE_REPLY_99"},
                },
            ],
            "final_text": "SEED_FALLBACK",
        },
        "seed_sessions": [
            {"title": "Alpha Diff Session", "prompt": "SEED_ALPHA_EDIT"},
            {"title": "Beta Chat Session", "prompt": "SEED_BETA_CHAT"},
        ],
        "keystrokes": [
            {"send": "/sessions", "wait": 0.3},
            {"send": "\\r", "wait_text": "Alpha Diff Session"},
            {"send": "Alpha Diff Session", "wait": 0.4},
            {"send": "\\r", "wait_text": "ALPHA_TIMELINE_REPLY_88", "capture_has": ["ALPHA_TIMELINE_REPLY_88", "1 edit"]},
            {"send": "/diff", "wait": 0.3},
            {"send": "\\r", "wait_text": "NEW_VAL", "capture_has": ["diff_target.py", "OLD_VAL", "NEW_VAL"]},
        ],
        "expect_text": ["ALPHA_TIMELINE_REPLY_88", "OLD_VAL", "NEW_VAL"],
        "check_files": ["diff_target.py"],
    })
    add({
        "id": "tui_inline_shell_command",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "llm_script": {"title_text": "TUI Shell", "final_text": "OK"},
        "keystrokes": [
            {"send": "!python3 -c \"open('bang_out.txt','w').write(str(19*23));print(19*23)\"", "wait": 0.3},
            {"send": "\\r", "wait_file_contains": {"file": "bang_out.txt", "contains": "437"}, "wait_text": "437"},
        ],
        "expect_text": ["437"],
        "check_files": ["bang_out.txt"],
    })
    add({
        "id": "tui_mini_interface_startup",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "use_tmux": True,
        "ready_text": "Build",
        "tui_args": ["mini", "--server", "${BASE_URL}"],
        "llm_script": {"title_text": "Mini", "final_text": "MINI_REPLY_8842"},
        "keystrokes": [
            {"send": "Hello mini", "wait": 0.3},
            {"send": "\\r", "wait_text": "MINI_REPLY_8842"},
        ],
        "require_prompt_response": True,
        "expected_prompt_text": "Hello mini",
        "post_submit_expect_text": ["MINI_REPLY_8842"],
        "expect_text": ["Build", "MINI_REPLY_8842"],
        "verify_sessions_min": 1,
        "verify_session_messages_turns": [
            {"type": "user", "contains": "Hello mini"},
            {"type": "assistant", "contains": "MINI_REPLY_8842"},
        ],
        "verify_session_messages_contain": ["MINI_REPLY_8842"],
    })

    # =========================================================================
    # Family 16: webui_playwright_cross_surface (2 cases)
    # =========================================================================
    add({
        "id": "webui_offline_assets_and_seeded_session",
        "family": "webui_playwright_cross_surface",
        "kind": "webui_playwright",
        "seed_session_title": "Cross-Surface Seeded Session",
        "seed_session_prompt": "SEEDED_PROMPT_482",
        "seed_session_reply": "SEEDED_REPLY_917",
        "browser_followup": {
            "prompt": "SEEDED_FOLLOWUP_483",
            "reply": "SEEDED_FOLLOWUP_REPLY_918",
        },
        "llm_script": {
            "title_text": "Cross-Surface Seeded Session",
            "prompt_rules": [
                {"contains": "SEEDED_FOLLOWUP_483", "match_last_user": True, "response": {"text": "SEEDED_FOLLOWUP_REPLY_918"}},
                {"contains": "SEEDED_PROMPT_482", "match_last_user": True, "response": {"text": "SEEDED_REPLY_917"}},
            ],
            "final_text": "SEEDED_FALLBACK",
        },
        "use_playwright": True,
    })
    add({
        "id": "webui_auth_and_reload_persistence",
        "family": "webui_playwright_cross_surface",
        "kind": "webui_playwright",
        "files": {"hello.py": "print('hello webui')\n"},
        "seed_session_title": "Reload Persistence Session",
        "llm_script": {
            "title_text": "Web Stream",
            "prompt_rules": [
                {
                    "contains": "STREAM_WEB_NOW",
                    "response": {
                        "chunks": ["WEB_STREAM_FIRST_91 ", "WEB_STREAM_SECOND_92"],
                        "gate_after_first": True,
                        "gate_file": "${GATE_FILE}",
                    },
                }
            ],
            "final_text": "WEB_FALLBACK",
        },
        "test_unauth_login": True,
        "test_streaming": {
            "prompt": "STREAM_WEB_NOW",
            "first": "WEB_STREAM_FIRST_91",
            "second": "WEB_STREAM_SECOND_92",
        },
        "use_playwright": True,
    })
    add({
        "id": "cli_mcp_add_and_tool_call",
        "family": "mcp_client_integration",
        "kind": "server_api",
        "stage_stdio_mcp": True,
        "stage_http_mcp": True,
        "check_mcp_config_json": True,
        "llm_script": {
            "title_text": "CLI MCP Add",
            "steps": [
                {
                    "tool_calls": [
                        {
                            "id": "mcp_cli_exec_1",
                            "name": "execute",
                            "arguments": {
                                "code": "const r = await tools.calc_cli.add_numbers({ a: 19, b: 23 }); return JSON.stringify(r)"
                            },
                        }
                    ]
                },
            ],
            "final_text": "MCP_CLI_DONE",
        },
        "steps": [
            {
                "name": "add_stdio",
                "action": "cli_api",
                "no_server_flag": True,
                "args": ["mcp", "add", "calc_cli", "--env", "MCP_CLI_ENV=hello", "--", "python3", "${STDIO_MCP}"],
                "check_stdout_contains": ["calc_cli"],
            },
            {
                "name": "add_remote",
                "action": "cli_api",
                "no_server_flag": True,
                "args": ["mcp", "add", "remote_cli", "--url", "${HTTP_MCP_URL}", "--header", "X-Mcp-Test=1"],
                "check_stdout_contains": ["remote_cli"],
            },
            {"name": "restart_after_add", "action": "restart", "sigkill": False},
            {"name": "create_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "CLI MCP Run"}, "save": {"sid": "data.id"}},
            {"name": "run_prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Add 19 and 23 via CLI-added MCP", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_done", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {
                "name": "msgs",
                "method": "GET",
                "path": "/api/session/${sid}/message?directory=${DIR_Q}",
                "check_message_records": {
                    "min_turns": 2,
                    "ordered_turns": [
                        {"type": "user", "contains": "Add 19 and 23"},
                        {"type": "assistant", "contains": "MCP_CLI_DONE"},
                    ],
                    "required_tools": [
                        {"name_contains": "execute", "status": "completed", "output_contains": "42"},
                    ],
                },
            },
            {
                "name": "cli_mcp_list",
                "action": "cli_api",
                "args": ["mcp", "list"],
                "check_stdout_contains": ["calc_cli", "remote_cli", "connected"],
            },
            {
                "name": "api_mcp_list",
                "method": "GET",
                "path": "/api/mcp?location[directory]=${DIR_Q}",
                "check_contains": ["calc_cli", "remote_cli", "connected"],
                "check_mcp_servers": {
                    "required": [
                        {"name": "calc_cli", "status": "connected"},
                        {"name": "remote_cli", "status": "connected"},
                    ]
                },
            },
        ],
        "check_tool_results_contain": {"mcp_cli_exec_1": "sum=42"},
    })
    add({
        "id": "perm_cli_ask_auto_vs_default",
        "family": "permissions_policy",
        "kind": "agent_run",
        "config_overrides": {
            "permissions": [{"action": "shell", "resource": "*", "effect": "ask"}],
        },
        "invocations": [
            {
                "args": ["run", "--standalone", "--model", "mock/mock-1", "Run blocked shell NOAUTO_88"],
                "stdout_contains": ["NOAUTO_DONE_88"],
                "check_default_streams": True,
            },
            {
                "args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Run allowed shell WITHAUTO_89"],
                "stdout_contains": ["WITHAUTO_DONE_89"],
                "check_default_streams": True,
            },
        ],
        "llm_script": {
            "title_text": "Ask vs Auto",
            "prompt_rules": [
                {
                    "contains": "NOAUTO_88",
                    "match_last_user": True,
                    "tool_call_id": "sh_noauto_88",
                    "before_tool": {"tool_calls": [{"id": "sh_noauto_88", "name": "shell", "arguments": {"command": "echo NOAUTO_BAD > noauto_blocked.txt"}}]},
                    "response": {"text": "NOAUTO_DONE_88"},
                },
                {
                    "contains": "WITHAUTO_89",
                    "match_last_user": True,
                    "tool_call_id": "sh_auto_89",
                    "before_tool": {"tool_calls": [{"id": "sh_auto_89", "name": "shell", "arguments": {"command": "echo AUTO_GOOD > auto_ok.txt"}}]},
                    "response": {"text": "WITHAUTO_DONE_89"},
                },
            ],
            "final_text": "FALLBACK",
        },
        "check_files": ["noauto_blocked.txt", "auto_ok.txt"],
    })
    add({
        "id": "cli_auth_login_key_pty",
        "family": "cli_help_flags_errors",
        "kind": "auth_login_pty",
        "no_config": True,
        "integration": "openai",
        "secret_key": "sk-pty-login-test-123",
    })
    add({
        "id": "tui_default_entry_service_reuse_and_continue",
        "family": "tui_pty_deterministic",
        "kind": "tui_default_entry",
        "first_prompt": "DEFAULT_START_PROMPT_51",
        "first_reply": "DEFAULT_START_REPLY_51",
        "continue_prompt": "CONTINUE_PROMPT_52",
        "continue_reply": "CONTINUE_REPLY_52",
        "llm_script": {
            "title_text": "Default Entry",
            "prompt_rules": [
                {"contains": "CONTINUE_PROMPT_52", "match_last_user": True, "response": {"text": "CONTINUE_REPLY_52"}},
                {"contains": "DEFAULT_START_PROMPT_51", "match_last_user": True, "response": {"text": "DEFAULT_START_REPLY_51"}},
            ],
            "final_text": "DEFAULT_FALLBACK",
        },
    })
    add({
        "id": "webui_cli_run_to_browser_handoff",
        "family": "webui_playwright_cross_surface",
        "kind": "webui_playwright",
        "seed_via_cli_run": True,
        "seed_session_title": "CLI Origin Handoff",
        "seed_session_prompt": "CLI_ORIGIN_PROMPT_81",
        "seed_session_reply": "CLI_ORIGIN_REPLY_81",
        "browser_followup": {
            "prompt": "BROWSER_FOLLOWUP_82",
            "reply": "BROWSER_FOLLOWUP_REPLY_82",
        },
        "llm_script": {
            "title_text": "CLI Origin Handoff",
            "prompt_rules": [
                {"contains": "BROWSER_FOLLOWUP_82", "match_last_user": True, "response": {"text": "BROWSER_FOLLOWUP_REPLY_82"}},
                {"contains": "CLI_ORIGIN_PROMPT_81", "match_last_user": True, "response": {"text": "CLI_ORIGIN_REPLY_81"}},
            ],
            "final_text": "HANDOFF_FALLBACK",
        },
        "use_playwright": True,
    })

    return cases


def main() -> None:
    """Write the expanded 16-family case manifest to tests/data/cases/cases.json."""
    cases = build_cases()
    fams = sorted({c["family"] for c in cases})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"version": 2, "families": fams, "cases": cases}, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(cases)} cases across {len(fams)} families to {OUT}")
    for fam in fams:
        cnt = sum(1 for c in cases if c["family"] == fam)
        print(f"  {fam:32s} {cnt:3d} cases")


if __name__ == "__main__":
    main()
