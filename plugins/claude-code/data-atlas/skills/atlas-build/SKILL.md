---
name: atlas-build
description: Build or refresh a data atlas - a git repository of cited claims about data systems, datasets, fields, processes, lineage, rules and meanings, collected from catalog metadata and source code by extractor and verifier subagents. Use when asked to build, extend, refresh or verify an atlas, or to collect lineage, column origins or filter rules across systems and codebases.
allowed-tools: mcp__plugin_data-atlas_agent-skills__atlas_locate, mcp__plugin_data-atlas_agent-skills__atlas_progress, mcp__plugin_data-atlas_agent-skills__atlas_declare, mcp__plugin_data-atlas_agent-skills__atlas_import_catalog, mcp__plugin_data-atlas_agent-skills__atlas_add_sources, mcp__plugin_data-atlas_agent-skills__atlas_add_datasets, mcp__plugin_data-atlas_agent-skills__atlas_plan_reviews, mcp__plugin_data-atlas_agent-skills__atlas_record_verdicts, mcp__plugin_data-atlas_agent-skills__atlas_find, mcp__plugin_data-atlas_agent-skills__atlas_about, mcp__plugin_data-atlas_agent-skills__atlas_query, mcp__plugin_data-atlas_agent-skills__atlas_schema
---

# Build a data atlas

You orchestrate. The atlas tools do the exact work. Subagents read the sources. You talk to the user, call the tools, start the subagents and report. You never read a subagent's findings and you never repeat them.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

The server picks the atlas directory from the project. Pass the directory that `atlas_locate` returns as `atlas_dir` to every other atlas tool.

## Data safety

1. Collect metadata only: catalog metadata, source code, definitions and notes. Read or profile table data only after the user approves that read.
2. Never put a credential in a command, a file, a tool argument or a subagent prompt. If a step needs a credential, the user supplies it outside this session.
3. The user runs the export of catalog metadata, or approves the exact command before you run it.

## Steps

1. Call `atlas_locate` with the absolute path of your working directory. It returns the atlas directory of the project, and creates it as a git repository when it is new. Do not ask the user for a directory.
2. Call `atlas_progress` to see what the atlas holds.
3. Declare the systems and codebases. A system is a deployed data store or application. A codebase is a repository or service that the organization writes. Propose the list, ask the user to confirm it, and call `atlas_declare`. A statement names each thing by its key, in the form that the tools print, such as `system:shop` or `codebase:etl`. A key holds a bare name: lowercase words joined by `-`. `atlas_find` counts a space, `_` and `-` as one character. If the user uses another name for a system or codebase, such as an acronym, add a name statement with it, so that `atlas_find` finds it. Set `origin` to who stated them, `content` to their words, `agent` to Claude and `model` to your model name.
4. Import catalog metadata. One rows file holds the catalog of one declared system. Ask the user to export each system into its own rows file, or to approve the export command. Call `atlas_import_catalog` once for each rows file. The tool keeps the rows file and the definitions of views and routines under `catalog/` in the atlas directory, and plans extract tasks for the definitions. If it refuses the file, fix the named lines or ask the user to fix the export.
5. Add sources. For each declared system or codebase with files, call `atlas_add_sources` with its key, its root directory and the patterns of files that hold logic about data: SQL, transformation code, job definitions, data access code, schema definitions, and notes such as glossaries and data dictionaries. Leave out tests, generated files and vendored code unless the user asks for them.
6. Declare the concepts that the glossaries and notes define, so that an extractor can state a meaning or a formula from them. Read those notes, propose each concept with its definition as the note writes it, ask the user to confirm, and declare the confirmed concepts with `atlas_declare`, with the user's words as `content`.
7. Extract. Start extractor subagents with task kind `extract` (see Subagents). When they finish, call `atlas_progress`. Repeat until no extract task is pending or claimed.
8. Review. Call `atlas_plan_reviews`. Start verifier subagents with task kind `review` in the same way, until no review task is pending, claimed or judging.
9. Give fields a meaning.
   1. List the datasets and field names with `atlas_find`, `atlas_about`, `atlas_schema` and `atlas_query`. `atlas_about` on a system lists its datasets, and on a dataset its fields.
   2. Propose a short list of concepts for the field names that no declared concept covers, each with a definition. Ask the user to confirm, correct or extend it. Declare the confirmed concepts with `atlas_declare`, with the user's words as `content`. Declare a concept relation when the user states one.
   3. Call `atlas_add_datasets` for each system.
   4. Repeat steps 7 and 8.
10. Report. Call `atlas_progress` and give the user its task counts, each failed task with its last problems, and the claim counts by state. A superseded task is not a failure: its document changed, and the new revision has its own tasks. Do not list claims. To see contested claims, the user can ask a question with the atlas-lookup skill. The user can also decide them (see Decisions of the user).
11. Commit. In the atlas directory, add each of `catalog/`, `claims/`, `verdicts/` and `readings/` that exists, and commit with a message that names the systems and codebases of this run. `.work/` holds local state and ignores itself.

To refresh an atlas:

1. Run step 2, and step 4 for each system whose catalog changed.
2. Run step 5 again with the same keys, roots and patterns. A changed file gets new units and new extract tasks, and the unfinished tasks of its earlier revision end as superseded. A unit that did not change gets no second task. A file that is gone makes its claims stale.
3. Run steps 7 and 8 for the new tasks, then step 9.3 and steps 7 and 8 again, then steps 10 and 11.

A claim whose quoted text is still in the new source keeps its state and its verdicts, and the other claims of a changed source go stale. A stale claim whose quoted text comes back is in force again.

## Decisions of the user

When the user decides a contested claim, or confirms or rejects a claim, call `atlas_record_verdicts` with one judgment for each claim and `person` set to the user's name. To list the contested claims, select them from the claim table with `atlas_query`, with the state as a parameter: `select id from claim where state = :state` with `parameters` `{"state": "contested"}`.

## Subagents

Start a subagent with the Agent tool. The extractor is `data-atlas:atlas-extractor`. The verifier is `data-atlas:atlas-verifier`. Start several in one message to run them in parallel.

1. The prompt of a subagent holds only the atlas directory, the task kind, the model name and the task limit. The extractor's model name is `haiku`. The verifier's model name is `opus`.
2. The task limit is 5. A subagent stops at the limit, so that the context of each subagent stays short and a failed subagent leaves few claimed tasks. Start one subagent for each 5 open tasks, and at most eight at a time.
3. A subagent's final message is one line of counts. Do not ask for more. Take the state of the atlas from `atlas_progress`.
4. A task stays claimed or judging while its subagent holds the lease. If `atlas_progress` still shows such tasks after every subagent finished, a subagent left them. Another subagent can claim them when the lease ends, which the server setting `lease` decides. Tell the user, and start subagents for them then.
5. A refused submission uses one attempt. After the attempt limit the task fails. Planning does not repeat a failed task. Report it and do not retry it yourself.
