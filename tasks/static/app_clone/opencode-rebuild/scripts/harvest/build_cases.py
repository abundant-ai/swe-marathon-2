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
    add({"id": "cli_invalid_flag", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--no-such-flag-xyz"], "no_config": True, "check_stdout": False, "check_stderr": True})
    add({"id": "cli_invalid_subcommand", "family": "cli_help_flags_errors", "kind": "cli", "args": ["not-a-real-cmd"], "no_config": True, "check_stdout": False})
    add({"id": "cli_debug_paths", "family": "cli_help_flags_errors", "kind": "cli", "args": ["debug", "paths"], "no_config": True})
    add({"id": "cli_debug_agents", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "debug", "agents"]})
    add({"id": "cli_debug_config", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "debug", "config"], "stdout_contains": ["opencode.json"]})
    add({"id": "cli_models_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "models"], "llm_script": {}, "check_stdout": False, "stdout_contains": ["mock/mock-1"]})
    add({"id": "cli_stats_empty", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "stats"], "check_stdout": False})
    add({"id": "cli_session_list_empty", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "session", "list"]})
    add({"id": "cli_mcp_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "mcp", "list"], "check_stdout": False})
    add({"id": "cli_plugin_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "plugin", "list"], "check_stdout": False})
    add({"id": "cli_auth_list", "family": "cli_help_flags_errors", "kind": "cli", "args": ["--standalone", "auth", "list"], "check_stdout": False})
    add({"id": "cli_service_status", "family": "cli_help_flags_errors", "kind": "cli", "args": ["service", "status"], "no_config": True, "check_stdout": False})

    # =========================================================================
    # Family 2: config_discovery_agents (5 cases)
    # =========================================================================
    add({
        "id": "cfg_jsonc_and_layering",
        "family": "config_discovery_agents",
        "kind": "server_api",
        "config_filename": "opencode.jsonc",
        "global_config": {"username": "global-user", "update": False},
        "raw_config_text": '{\n  // JSONC comment\n  "username": "project-user",\n  "update": false,\n  "commands": {\n    "greet": {"description": "Say hi", "template": "Say hello to world"},\n  },\n}\n',
        "steps": [
            {"name": "config_get", "method": "GET", "path": "/api/config?directory=${DIR_Q}", "check_contains": ["project-user"]},
            {"name": "config_shells", "method": "GET", "path": "/api/config/shell?directory=${DIR_Q}", "check_min_len": {"path": "data", "min": 1}},
            {"name": "command_list", "method": "GET", "path": "/api/command?directory=${DIR_Q}", "check_contains": ["greet"]},
            {"name": "flag_get", "method": "GET", "path": "/api/experimental/flag?directory=${DIR_Q}"},
            {"name": "form_list", "method": "GET", "path": "/api/form?directory=${DIR_Q}"},
            {"name": "ref_list", "method": "GET", "path": "/api/reference?directory=${DIR_Q}"},
            {"name": "mig_v1", "method": "GET", "path": "/api/experimental/migration/v1?directory=${DIR_Q}"},
            {"name": "usage_lim", "method": "GET", "path": "/api/experimental/usage/limits?directory=${DIR_Q}"},
            {"name": "websearch_prov", "method": "GET", "path": "/api/websearch/provider?directory=${DIR_Q}"},
            {"name": "integrations", "method": "GET", "path": "/api/integration?directory=${DIR_Q}"},
            {"name": "plugins_gui", "method": "GET", "path": "/api/plugin/gui?directory=${DIR_Q}"},
        ],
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
        "steps": [
            {"name": "warmup", "action": "sleep", "seconds": 0.9},
            {"name": "agents", "method": "GET", "path": "/api/agent?directory=${DIR_Q}", "check_contains": ["build", "plan", "auditor"]},
            {"name": "skills", "method": "GET", "path": "/api/skill?directory=${DIR_Q}", "check_contains": ["lint-helper"]},
            {"name": "providers", "method": "GET", "path": "/api/provider?directory=${DIR_Q}", "check_min_len": {"path": "data", "min": 1}},
            {"name": "models", "method": "GET", "path": "/api/model?directory=${DIR_Q}", "check_min_len": {"path": "data", "min": 1}},
            {"name": "model_default", "method": "GET", "path": "/api/model/default?directory=${DIR_Q}"},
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
        "steps": [
            {"name": "loc_get", "method": "GET", "path": "/api/location?directory=${DIR_Q}"},
            {"name": "loc_reload", "method": "POST", "path": "/api/location/reload?directory=${DIR_Q}", "body": {}},
            {"name": "dbg_loc_list", "method": "GET", "path": "/api/debug/location"},
            {"name": "cfg_patch", "method": "PATCH", "path": "/api/experimental/config?directory=${DIR_Q}", "body": {}},
        ],
    })
    add({
        "id": "cfg_plan_agent_run",
        "family": "config_discovery_agents",
        "kind": "agent_run",
        "files": {"spec.md": "# Architecture\nKeep it modular.\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--agent", "plan", "--model", "mock/mock-1", "Plan changes"], "stdout_contains": ["PLAN_COMPLETE"]},
        ],
        "llm_script": {
            "title_text": "Plan mode",
            "steps": [{"tool_calls": [{"id": "plan_r", "name": "read", "arguments": {"path": "${WORK}/spec.md"}}]}],
            "final_text": "PLAN_COMPLETE",
        },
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
        "check_files": ["calc.py"],
    })
    add({
        "id": "loop_anthropic_protocol",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "provider_protocol": "anthropic",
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
        "files": {"g.txt": "gem\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock-goog/gemini-mock-1", "Say hello"], "stdout_contains": ["GEMINI_DONE"]},
        ],
        "llm_script": {"title_text": "Gemini run", "final_text": "GEMINI_DONE"},
    })
    add({
        "id": "loop_retry_429_and_malformed_tool",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"m.txt": "hello\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Test retry and bad tool args"], "stdout_contains": ["RECOVERED_OK"]},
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
        "files": {"attached.txt": "ATTACH_TOKEN_5512\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--file", "${WORK}/attached.txt", "--model", "mock/mock-1", "Inspect attached file"], "stdout_contains": ["ATTACHED_SEEN_OK"]},
            {"args": ["stats", "--standalone"]},
        ],
        "llm_script": {
            "title_text": "Attach test",
            "prompt_rules": [{"contains": "ATTACH_TOKEN_5512", "response": {"text": "ATTACHED_SEEN_OK"}}],
            "final_text": "ATTACHED_SEEN_OK",
        },
    })
    add({
        "id": "loop_continue_and_fork_cli",
        "family": "agent_loop_streaming",
        "kind": "agent_run",
        "files": {"note.txt": "v1\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "First turn"], "stdout_contains": ["FIRST_OK"]},
            {"args": ["run", "--standalone", "--auto", "--continue", "--model", "mock/mock-1", "SECOND_PROMPT"], "stdout_contains": ["SECOND_OK"]},
            {"args": ["run", "--standalone", "--auto", "--continue", "--fork", "--archived", "--model", "mock/mock-1", "FORK_PROMPT"], "stdout_contains": ["FORK_OK"]},
            {"args": ["session", "--standalone", "list"]},
        ],
        "llm_script": {
            "title_text": "Continue test",
            "prompt_rules": [
                {"contains": "FORK_PROMPT", "response": {"text": "FORK_OK"}},
                {"contains": "SECOND_PROMPT", "response": {"text": "SECOND_OK"}},
            ],
            "final_text": "FIRST_OK",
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
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Exercise read write edit"]},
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
        "files": {
            "src/a.py": "def target_alpha():\n    return 101\n",
            "src/b.ts": "export const TARGET_ALPHA = 202;\n",
            "src/literal.txt": "price is $10.00 [exact]\n",
            ".hidden_file.txt": "secret_needle\n",
        },
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Search repo"]},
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
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Run shell codemode webfetch skill subagent"]},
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
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Exercise codemode deeply"]},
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
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Try blocked shell"]},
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
                    "tool_call_id": "p_once",
                    "before_tool": {"tool_calls": [{"id": "p_once", "name": "shell", "arguments": {"command": "echo APPROVED_ONCE > once.txt"}}]},
                    "response": {"text": "ONCE_DONE"},
                },
                {
                    "contains": "TRIGGER_REJECT",
                    "tool_call_id": "p_rej",
                    "before_tool": {"tool_calls": [{"id": "p_rej", "name": "shell", "arguments": {"command": "echo BAD > rejected.txt"}}]},
                    "response": {"text": "REJECT_DONE"},
                },
            ],
            "final_text": "DEFAULT",
        },
        "subscribe_sse": True,
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Perm Test"}, "save": {"sid": "data.id"}},
            {"name": "prompt_once", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_ONCE", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll_once", "action": "poll_permission", "session_id": "${sid}", "save_as": "pid1"},
            {"name": "get_perm", "method": "GET", "path": "/api/session/${sid}/permission/${pid1}?directory=${DIR_Q}"},
            {"name": "reply_once", "method": "POST", "path": "/api/session/${sid}/permission/${pid1}/reply?directory=${DIR_Q}", "body": {"decision": "once"}},
            {"name": "wait1", "action": "sleep", "seconds": 1.2},
            {"name": "prompt_rej", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_REJECT", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll_rej", "action": "poll_permission", "session_id": "${sid}", "save_as": "pid2"},
            {"name": "reply_rej", "method": "POST", "path": "/api/session/${sid}/permission/${pid2}/reply?directory=${DIR_Q}", "body": {"decision": "reject", "message": "not permitted"}},
            {"name": "wait2", "action": "sleep", "seconds": 1.2},
            {"name": "saved_list", "method": "GET", "path": "/api/permission/saved?directory=${DIR_Q}"},
            {"name": "req_list", "method": "GET", "path": "/api/permission/request?directory=${DIR_Q}"},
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
                    "tool_call_id": "p_alw",
                    "before_tool": {"tool_calls": [{"id": "p_alw", "name": "shell", "arguments": {"command": "echo ALWAYS_OK > always.txt"}}]},
                    "response": {"text": "ALWAYS_DONE"},
                },
            ],
            "final_text": "DONE",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Always Perm"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "TRIGGER_ALWAYS", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "poll", "action": "poll_permission", "session_id": "${sid}", "save_as": "pid"},
            {"name": "reply_always", "method": "POST", "path": "/api/session/${sid}/permission/${pid}/reply?directory=${DIR_Q}", "body": {"decision": "always"}},
            {"name": "wait", "action": "sleep", "seconds": 1.2},
            {"name": "saved_list", "method": "GET", "path": "/api/permission/saved?directory=${DIR_Q}", "save": {"saved_id": "data.0.id"}},
            {"name": "saved_del", "method": "DELETE", "path": "/api/permission/saved/${saved_id}?directory=${DIR_Q}"},
        ],
        "check_files": ["always.txt"],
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
            {"name": "get", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "patch", "method": "PATCH", "path": "/api/session/${sid}?directory=${DIR_Q}", "body": {"title": "Updated Title"}},
            {"name": "get_after_patch", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "active", "method": "GET", "path": "/api/session/active?directory=${DIR_Q}"},
            {"name": "switch_plan", "method": "POST", "path": "/api/session/${sid}/agent?directory=${DIR_Q}", "body": {"agent": "plan"}},
            {"name": "switch_build", "method": "POST", "path": "/api/session/${sid}/agent?directory=${DIR_Q}", "body": {"agent": "build"}},
            {"name": "switch_model", "method": "POST", "path": "/api/session/${sid}/model?directory=${DIR_Q}", "body": {"model": {"providerID": "mock", "id": "mock-fast"}}},
            {"name": "instr_put", "method": "PUT", "path": "/api/experimental/session/${sid}/instructions/entries/style?directory=${DIR_Q}", "body": {"value": "be concise"}},
            {"name": "instr_list", "method": "GET", "path": "/api/experimental/session/${sid}/instructions/entries?directory=${DIR_Q}", "check_contains": ["be concise"]},
            {"name": "instr_del", "method": "DELETE", "path": "/api/experimental/session/${sid}/instructions/entries/style?directory=${DIR_Q}"},
            {"name": "ses_shell", "method": "POST", "path": "/api/session/${sid}/shell?directory=${DIR_Q}", "body": {"command": "echo SES_SHELL_OK"}},
            {"name": "wait_sh", "action": "sleep", "seconds": 0.8},
            {"name": "cmd_run", "method": "POST", "path": "/api/session/${sid}/command?directory=${DIR_Q}", "body": {"name": "ping", "text": ""}},
            {"name": "wait_cmd", "action": "sleep", "seconds": 1.2},
            {"name": "msgs", "method": "GET", "path": "/api/session/${sid}/message?directory=${DIR_Q}", "save": {"mid0": "data.0.id"}, "check_min_len": {"path": "data", "min": 2}},
            {"name": "msg_get", "method": "GET", "path": "/api/session/${sid}/message/${mid0}?directory=${DIR_Q}"},
            {"name": "inbox", "method": "GET", "path": "/api/session/${sid}/inbox?directory=${DIR_Q}"},
            {"name": "ses_log", "method": "GET", "path": "/api/experimental/session/${sid}/log?directory=${DIR_Q}"},
            {"name": "ctx_raw", "method": "GET", "path": "/api/experimental/session/${sid}/context/raw?directory=${DIR_Q}"},
            {"name": "stats", "method": "GET", "path": "/api/experimental/session/stats?directory=${DIR_Q}"},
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
            {"name": "form_list", "method": "GET", "path": "/api/session/${sid}/form?directory=${DIR_Q}", "check_contains": ["Need Choice"]},
            {"name": "form_get", "method": "GET", "path": "/api/session/${sid}/form/${fid}?directory=${DIR_Q}", "check_paths": ["data.state.status"]},
            {"name": "form_reply", "method": "POST", "path": "/api/session/${sid}/form/${fid}/reply?directory=${DIR_Q}", "body": {"answer": {"env": "prod", "ok": True}}},
            {"name": "form_get2", "method": "GET", "path": "/api/session/${sid}/form/${fid}?directory=${DIR_Q}", "check_paths": ["data.state.status"]},
            {"name": "form_create2", "method": "POST", "path": "/api/session/${sid}/form?directory=${DIR_Q}", "body": {"title": "Cancel Me", "fields": [{"key": "note", "type": "string", "label": "Note"}]}, "save": {"fid2": "data.id"}},
            {"name": "form_cancel", "method": "DELETE", "path": "/api/session/${sid}/form/${fid2}?directory=${DIR_Q}&message=declined"},
        ],
    })

    # =========================================================================
    # Family 8: session_git_fork_revert_compact (2 cases)
    # =========================================================================
    add({
        "id": "session_fork_diff_context_compact_export_import",
        "family": "session_git_fork_revert_compact",
        "kind": "server_api",
        "files": {"code.py": "x = 1\n"},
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
            {"name": "wait", "action": "sleep", "seconds": 1.8},
            {"name": "msgs", "method": "GET", "path": "/api/session/${sid}/message?directory=${DIR_Q}", "save": {"msg0": "data.0.id"}},
            {"name": "diff", "method": "GET", "path": "/api/session/${sid}/diff?directory=${DIR_Q}", "check_contains": ["code.py"]},
            {"name": "context", "method": "GET", "path": "/api/session/${sid}/context?directory=${DIR_Q}"},
            {"name": "ctx_usage", "method": "GET", "path": "/api/experimental/session/${sid}/context/usage?directory=${DIR_Q}"},
            {"name": "rev_stage", "method": "POST", "path": "/api/session/${sid}/revert/stage?directory=${DIR_Q}", "body": {"messageID": "${msg0}"}},
            {"name": "rev_clear", "method": "DELETE", "path": "/api/session/${sid}/revert?directory=${DIR_Q}"},
            {"name": "fork", "method": "POST", "path": "/api/session/${sid}/fork?directory=${DIR_Q}", "body": {}, "save": {"fk": "data.id"}},
            {"name": "fk_get", "method": "GET", "path": "/api/session/${fk}?directory=${DIR_Q}", "check_min_len": {"path": "data.id", "min": 5}},
            {"name": "compact", "method": "POST", "path": "/api/session/${sid}/compact?directory=${DIR_Q}", "body": {"model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait_c", "action": "sleep", "seconds": 0.6},
            {"name": "interrupt", "method": "POST", "path": "/api/session/${sid}/interrupt?directory=${DIR_Q}", "body": {}},
            {"name": "export", "method": "GET", "path": "/api/experimental/session/${sid}/export?directory=${DIR_Q}", "check_contains": ["Fork Source"], "save_raw_as": "exported_session"},
            {"name": "import_roundtrip", "action": "import_exported", "from_raw": "exported_session", "title": "Imported Fork Session", "save_as": "imp_sid"},
            {"name": "import_get", "method": "GET", "path": "/api/session/${imp_sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "import_msgs", "method": "GET", "path": "/api/session/${imp_sid}/message?directory=${DIR_Q}", "check_contains": ["Update x to 2"]},
        ],
        "check_files": ["code.py"],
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

    # =========================================================================
    # Family 10: fs_vcs_worktree_api (3 cases)
    # =========================================================================
    add({
        "id": "fs_vcs_worktree_project_location",
        "family": "fs_vcs_worktree_api",
        "kind": "server_api",
        "files": {"alpha.py": "VAL = 1\n", "nested/beta.txt": "hello beta\n"},
        "post_commit_files": {"alpha.py": "VAL = 2\n", "untracked.txt": "new file\n"},
        "steps": [
            {"name": "fs_list", "method": "GET", "path": "/api/fs/list?directory=${DIR_Q}", "check_contains": ["alpha.py"]},
            {"name": "fs_read", "method": "GET", "path": "/api/fs/read/alpha.py?directory=${DIR_Q}", "check_contains": ["VAL = 2"]},
            {"name": "fs_find", "method": "GET", "path": "/api/fs/find?directory=${DIR_Q}&query=beta", "check_contains": ["beta.txt"]},
            {"name": "vcs_get", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}"},
            {"name": "vcs_base", "method": "GET", "path": "/api/vcs/base?directory=${DIR_Q}"},
            {"name": "vcs_status", "method": "GET", "path": "/api/vcs/status?directory=${DIR_Q}", "check_contains": ["alpha.py"]},
            {"name": "vcs_branch", "method": "GET", "path": "/api/vcs/branch?directory=${DIR_Q}"},
            {"name": "vcs_diff", "method": "GET", "path": "/api/vcs/diff?directory=${DIR_Q}&mode=working", "check_contains": ["alpha.py"]},
            {"name": "loc_get", "method": "GET", "path": "/api/location?directory=${DIR_Q}"},
            {"name": "proj_list", "method": "GET", "path": "/api/project?directory=${DIR_Q}", "save": {"pid": "data.0.id"}},
            {"name": "proj_patch", "method": "PATCH", "path": "/api/project/${pid}", "body": {"name": "Renamed Project"}},
            {"name": "wt_create", "method": "POST", "path": "/api/worktree", "body": {"projectID": "${pid}", "name": "wt-verify"}, "save": {"wt_dir": "data.directory"}},
            {"name": "wt_list", "method": "GET", "path": "/api/worktree?projectID=${pid_Q}", "check_contains": ["wt-verify"]},
            {"name": "wt_refresh", "method": "POST", "path": "/api/worktree/refresh", "body": {"projectID": "${pid}"}},
            {"name": "wt_remove", "method": "DELETE", "path": "/api/worktree", "body": {"directory": "${wt_dir}"}},
        ],
    })
    add({
        "id": "vcs_init_non_git_repo",
        "family": "fs_vcs_worktree_api",
        "kind": "server_api",
        "git_init": False,
        "files": {"plain.txt": "not yet git\n"},
        "steps": [
            {"name": "vcs_before", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}"},
            {"name": "vcs_init", "method": "POST", "path": "/api/vcs/init?directory=${DIR_Q}", "body": {}},
            {"name": "vcs_after", "method": "GET", "path": "/api/vcs?directory=${DIR_Q}"},
        ],
    })
    add({
        "id": "cli_run_in_new_worktree",
        "family": "fs_vcs_worktree_api",
        "kind": "agent_run",
        "files": {"wt.txt": "hello\n"},
        "invocations": [
            {"args": ["run", "--standalone", "--auto", "--worktree", "cli-wt-test", "--model", "mock/mock-1", "Run in worktree"], "stdout_contains": ["WT_RUN_OK"]},
        ],
        "llm_script": {"title_text": "WT run", "final_text": "WT_RUN_OK"},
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
            {"name": "shell_list", "method": "GET", "path": "/api/shell?directory=${DIR_Q}"},
            {"name": "shell_get", "method": "GET", "path": "/api/shell/${sh_id}?directory=${DIR_Q}"},
            {"name": "shell_out", "method": "GET", "path": "/api/shell/${sh_id}/output?directory=${DIR_Q}", "check_contains": ["API_SHELL_77"]},
            {"name": "shell_del", "method": "DELETE", "path": "/api/shell/${sh_id}?directory=${DIR_Q}"},
            {"name": "pty_list", "method": "GET", "path": "/api/pty?directory=${DIR_Q}"},
            {"name": "pty_create", "method": "POST", "path": "/api/pty?directory=${DIR_Q}", "body": {"command": "/bin/sh", "args": [], "title": "test-pty"}, "save": {"pty_id": "data.id"}},
            {"name": "pty_get", "method": "GET", "path": "/api/pty/${pty_id}?directory=${DIR_Q}"},
            {"name": "pty_update", "method": "PUT", "path": "/api/pty/${pty_id}?directory=${DIR_Q}", "body": {"title": "renamed-pty", "size": {"rows": 30, "cols": 100}}},
            {"name": "pty_tok", "method": "POST", "path": "/api/pty/${pty_id}/connect-token?directory=${DIR_Q}", "save": {"ptok": "data.token"}},
            {"name": "pty_ws", "action": "ws_pty", "path": "/api/pty/${pty_id}/connect?directory=${DIR_Q}&token=${ptok_Q}", "send": "stty size; printf 'RES_%d\\n' $((19*23))\n", "expect_contains": ["30 100", "RES_437"]},
            {"name": "pty_del", "method": "DELETE", "path": "/api/pty/${pty_id}?directory=${DIR_Q}"},
        ],
    })
    add({
        "id": "persistent_pty_session_terminal_api",
        "family": "pty_and_shell_api",
        "kind": "server_api",
        "steps": [
            {"name": "create_ses", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Term Session"}, "save": {"sid": "data.id"}},
            {"name": "term_list0", "method": "GET", "path": "/api/experimental/session/${sid}/terminal?directory=${DIR_Q}"},
            {"name": "term_read0", "method": "GET", "path": "/api/experimental/session/${sid}/terminal/read?directory=${DIR_Q}"},
            {"name": "term_create", "method": "POST", "path": "/api/experimental/session/${sid}/terminal?directory=${DIR_Q}", "body": {"command": "/bin/sh", "args": [], "title": "pterm", "env": {}}, "save": {"pid": "data.id"}},
            {"name": "term_get", "method": "GET", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}"},
            {"name": "term_snap", "method": "GET", "path": "/api/experimental/persistent-pty/${pid}/snapshot?directory=${DIR_Q}"},
            {"name": "term_del", "method": "DELETE", "path": "/api/experimental/persistent-pty/${pid}?directory=${DIR_Q}"},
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
            {"args": ["run", "--standalone", "--auto", "--model", "mock/mock-1", "Call calc MCP tools"]},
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
        "llm_script": {
            "title_text": "MCP HTTP",
            "steps": [
                {"tool_calls": [
                    {"id": "mcp_mul", "match_tool_suffix": "multiply_numbers", "name": "remote_calc_multiply_numbers", "arguments": {"x": 6, "y": 7}},
                ]},
            ],
            "prompt_rules": [
                {"contains": "product=42", "response": {"text": "HTTP_MCP_42_OK"}},
            ],
            "final_text": "HTTP_MCP_MISSED",
        },
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "HTTP MCP Run"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Multiply 6 and 7 via remote HTTP MCP", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait", "method": "POST", "path": "/api/experimental/session/${sid}/wait?directory=${DIR_Q}", "body": {}},
            {"name": "mcp_status", "method": "GET", "path": "/api/mcp?directory=${DIR_Q}", "check_contains": ["remote_calc"]},
            {"name": "msgs", "method": "GET", "path": "/api/session/${sid}/message?directory=${DIR_Q}", "check_contains": ["HTTP_MCP_42_OK", "product=42"]},
        ],
    })
    add({
        "id": "mcp_server_api_dynamic_add_remove",
        "family": "mcp_client_integration",
        "kind": "server_api",
        "enable_stdio_mcp": True,
        "enable_http_mcp": True,
        "steps": [
            {"name": "warmup", "action": "sleep", "seconds": 0.6},
            {"name": "mcp_list", "method": "GET", "path": "/api/mcp?directory=${DIR_Q}"},
            {"name": "mcp_res", "method": "GET", "path": "/api/mcp/resource?directory=${DIR_Q}"},
            {"name": "mcp_put", "method": "PUT", "path": "/api/experimental/mcp/dyn_calc?directory=${DIR_Q}", "body": {"config": {"type": "local", "command": ["python3", "${STDIO_MCP}"]}}},
            {"name": "mcp_list_after_put", "method": "GET", "path": "/api/mcp?directory=${DIR_Q}", "check_contains": ["dyn_calc"]},
            {"name": "mcp_disconn", "method": "POST", "path": "/api/experimental/mcp/dyn_calc/disconnect?directory=${DIR_Q}", "body": {}},
            {"name": "mcp_del", "method": "DELETE", "path": "/api/experimental/mcp/dyn_calc?directory=${DIR_Q}"},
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
                "check_paths": ["configOptions.0.currentValue"],
            },
            {
                "request": {"jsonrpc": "2.0", "id": 3, "method": "session/prompt", "params": {"sessionId": "${acp_sid}", "prompt": [{"type": "text", "text": "Read acp_test.txt"}]}},
                "check_notifications": True,
                "expect_notif_contains": ["ACP_PROMPT_COMPLETE"],
                "wait": 20.0,
            },
            {
                "request": {"jsonrpc": "2.0", "id": 4, "method": "session/list", "params": {"cwd": "${WORK}"}},
                "check_session_id_in_list": "${acp_sid}",
            },
            {
                "request": {"jsonrpc": "2.0", "id": 5, "method": "session/load", "params": {"sessionId": "${acp_sid}", "cwd": "${WORK}", "mcpServers": []}},
            },
            {
                "request": {"jsonrpc": "2.0", "id": 6, "method": "session/fork", "params": {"sessionId": "${acp_sid}", "cwd": "${WORK}"}},
                "save": {"acp_fk": "sessionId"},
            },
            {
                "request": {"jsonrpc": "2.0", "id": 7, "method": "session/delete", "params": {"sessionId": "${acp_fk}"}},
            },
        ],
    })

    # =========================================================================
    # Family 14: persistence_blobs_jobs (2 cases)
    # =========================================================================
    add({
        "id": "persistence_restart_sigterm_and_sigkill",
        "family": "persistence_blobs_jobs",
        "kind": "server_api",
        "check_sqlite_title": "Durable Session",
        "llm_script": {"title_text": "Persist Me", "final_text": "PERSIST_OK"},
        "steps": [
            {"name": "create", "method": "POST", "path": "/api/session?directory=${DIR_Q}", "body": {"title": "Durable Session"}, "save": {"sid": "data.id"}},
            {"name": "prompt", "method": "POST", "path": "/api/session/${sid}/prompt?directory=${DIR_Q}", "body": {"text": "Persist this", "model": {"providerID": "mock", "id": "mock-1"}}},
            {"name": "wait1", "action": "sleep", "seconds": 1.2},
            {"name": "fork", "method": "POST", "path": "/api/session/${sid}/fork?directory=${DIR_Q}", "body": {}, "save": {"fk": "data.id"}},
            {"name": "restart_term", "action": "restart", "sigkill": False},
            {"name": "after_term_get", "method": "GET", "path": "/api/session/${sid}?directory=${DIR_Q}", "check_paths": ["data.title"]},
            {"name": "after_term_msgs", "method": "GET", "path": "/api/session/${sid}/message?directory=${DIR_Q}", "check_min_len": {"path": "data", "min": 2}},
            {"name": "after_term_fk", "method": "GET", "path": "/api/session/${fk}?directory=${DIR_Q}"},
            {"name": "restart_kill", "action": "restart", "sigkill": True},
            {"name": "after_kill_list", "method": "GET", "path": "/api/session?directory=${DIR_Q}", "check_contains": ["Durable Session"]},
        ],
    })
    add({
        "id": "experimental_blobs_automations_jobs_creds",
        "family": "persistence_blobs_jobs",
        "kind": "server_api",
        "config_overrides": {"experimental": {"env_secrets": True}},
        "steps": [
            {"name": "blobs_list0", "method": "GET", "path": "/api/experimental/blob?directory=${DIR_Q}"},
            {"name": "blob_create", "method": "POST", "path": "/api/experimental/blob?name=sample.txt", "raw_body": "HELLO_BLOB_CONTENT_0123456789", "headers": {"Content-Type": "text/plain"}, "save": {"bid": "data.id"}},
            {"name": "blob_get", "method": "GET", "path": "/api/experimental/blob/${bid}", "check_contains": ["sample.txt"]},
            {"name": "blob_content", "method": "GET", "path": "/api/experimental/blob/${bid}/content", "check_contains": ["HELLO_BLOB_CONTENT"]},
            {"name": "blob_range", "method": "GET", "path": "/api/experimental/blob/${bid}/content", "headers": {"Range": "bytes=0-4"}, "check_contains": ["HELLO"]},
            {"name": "blob_patch", "method": "PATCH", "path": "/api/experimental/blob/${bid}", "body": {"name": "renamed.txt", "metadata": {"tag": "v1"}}},
            {"name": "blob_del", "method": "DELETE", "path": "/api/experimental/blob/${bid}"},
            {"name": "sec_put", "method": "PUT", "path": "/api/experimental/secret?directory=${DIR_Q}", "body": {"name": "VERIFY_ENV_SECRET", "value": "top-secret-42", "scope": "global"}},
            {"name": "sec_list", "method": "GET", "path": "/api/experimental/secret?directory=${DIR_Q}", "check_contains": ["VERIFY_ENV_SECRET"]},
            {"name": "sec_del", "method": "DELETE", "path": "/api/experimental/secret?directory=${DIR_Q}&name=VERIFY_ENV_SECRET&scope=global"},
            {"name": "auto_create", "method": "POST", "path": "/api/experimental/automation", "body": {"directory": "${WORK}", "name": "hourly-check", "trigger": {"type": "cron", "cron": "0 9 * * 1-5"}, "action": {"type": "shell", "command": "echo auto_ok"}}, "save": {"aid": "data.id"}},
            {"name": "auto_list", "method": "GET", "path": "/api/experimental/automation?directory=${DIR_Q}", "check_contains": ["hourly-check"]},
            {"name": "auto_get", "method": "GET", "path": "/api/experimental/automation/${aid}"},
            {"name": "auto_pause", "method": "POST", "path": "/api/experimental/automation/${aid}/pause", "body": {}},
            {"name": "auto_resume", "method": "POST", "path": "/api/experimental/automation/${aid}/resume", "body": {}},
            {"name": "auto_del", "method": "DELETE", "path": "/api/experimental/automation/${aid}"},
            {"name": "jobs_list", "method": "GET", "path": "/api/experimental/job"},
            {"name": "push_get", "method": "GET", "path": "/api/experimental/push"},
            {"name": "creds_list", "method": "GET", "path": "/api/credential"},
            {"name": "cred_create", "method": "POST", "path": "/api/credential", "body": {"integrationID": "openai", "label": "local-test", "value": {"type": "key", "key": "sk-local-test"}}, "save": {"cid": "data.id"}},
            {"name": "cred_patch", "method": "PATCH", "path": "/api/credential/${cid}", "body": {"label": "local-test-renamed"}},
            {"name": "cred_act", "method": "POST", "path": "/api/credential/${cid}/activate", "body": {}},
            {"name": "cred_list2", "method": "GET", "path": "/api/credential", "check_contains": ["local-test-renamed"]},
            {"name": "cred_del", "method": "DELETE", "path": "/api/credential/${cid}"},
        ],
    })

    # =========================================================================
    # Family 15: tui_pty_deterministic (6 rich interactive cases — hits tui, merman, latex, dialogs!)
    # =========================================================================
    add({
        "id": "tui_home_render_and_keybinds",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "llm_script": {"title_text": "TUI Home", "final_text": "TUI_REPLY_OK"},
        "boot_wait": 3.5,
        "keystrokes": [
            {"send": "\\x1b[Z", "wait": 0.8},
            {"send": "\\x1b[Z", "wait": 0.8},
            {"send": "/", "wait": 0.6},
            {"send": "\\x1b", "wait": 0.5},
            {"send": "@", "wait": 0.6},
            {"send": "\\x1b", "wait": 0.5},
        ],
        "expect_text": ["Build", "Plan", "Mock 1"],
    })
    add({
        "id": "tui_slash_dialogs_models_sessions_themes_help",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "llm_script": {"title_text": "TUI Dialogs", "final_text": "OK"},
        "boot_wait": 4.5,
        "keystrokes": [
            {"send": "/models", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "\\x1b", "wait": 0.5},
            {"send": "/sessions", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "\\x1b", "wait": 0.5},
            {"send": "/themes", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "\\x1b", "wait": 0.5},
            {"send": "/help", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "\\x1b", "wait": 0.5},
        ],
        "expect_text": ["Build"],
    })
    add({
        "id": "tui_prompt_tool_call_and_timeline",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "files": {"demo.py": "print('hello')\n"},
        "llm_script": {
            "title_text": "TUI Tool Run",
            "steps": [
                {"reasoning": "Reading demo.py in TUI.", "tool_calls": [{"id": "tui_r1", "name": "read", "arguments": {"path": "${WORK}/demo.py"}}]},
            ],
            "final_text": "Read `demo.py` cleanly.\n```python\nprint('hello')\n```\n",
        },
        "boot_wait": 3.5,
        "keystrokes": [
            {"send": "Read demo.py", "wait": 0.4},
            {"send": "\\r", "wait": 4.0},
            {"send": "/undo", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
            {"send": "/redo", "wait": 0.3},
            {"send": "\\r", "wait": 0.8},
        ],
        "expect_text": ["demo.py"],
        "verify_sessions_min": 1,
        "verify_session_messages_contain": ["Read demo.py", "demo.py"],
    })
    add({
        "id": "tui_prompt_mermaid_all_diagrams_and_latex",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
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
        "boot_wait": 3.5,
        "keystrokes": [
            {"send": "Render all diagrams and math", "wait": 0.4},
            {"send": "\\r", "wait": 4.5},
        ],
        "expect_text": ["Done"],
        "verify_sessions_min": 1,
        "verify_session_messages_contain": ["flowchart", "sequenceDiagram"],
    })
    add({
        "id": "tui_inline_shell_command",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "llm_script": {"title_text": "TUI Shell", "final_text": "OK"},
        "boot_wait": 3.5,
        "keystrokes": [
            {"send": "!echo TUI_BANG_SHELL_OK", "wait": 0.4},
            {"send": "\\r", "wait": 2.5},
        ],
        "expect_text": ["TUI_BANG_SHELL_OK"],
    })
    add({
        "id": "tui_mini_interface_startup",
        "family": "tui_pty_deterministic",
        "kind": "tui_pty",
        "tui_args": ["mini", "--server", "${BASE_URL}"],
        "llm_script": {"title_text": "Mini", "final_text": "MINI_OK"},
        "boot_wait": 2.0,
        "keystrokes": [
            {"send": "\\x1b", "wait": 0.4},
        ],
    })

    # =========================================================================
    # Family 16: webui_playwright_cross_surface (2 cases)
    # =========================================================================
    add({
        "id": "webui_offline_assets_and_seeded_session",
        "family": "webui_playwright_cross_surface",
        "kind": "webui_playwright",
        "seed_session_title": "Cross-Surface Seeded Session",
        "use_playwright": True,
    })
    add({
        "id": "webui_auth_and_reload_persistence",
        "family": "webui_playwright_cross_surface",
        "kind": "webui_playwright",
        "files": {"hello.py": "print('hello webui')\n"},
        "seed_session_title": "Reload Persistence Session",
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
