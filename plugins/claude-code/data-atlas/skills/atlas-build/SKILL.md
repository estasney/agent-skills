---
name: atlas-build
description: Build or refresh a data atlas. Use when asked to build, extend, refresh or verify an atlas, or to collect lineage, column origins or filter rules across systems and codebases.
allowed-tools: mcp__plugin_data-atlas_agent-skills__atlas_locate, mcp__plugin_data-atlas_agent-skills__atlas_progress, mcp__plugin_data-atlas_agent-skills__atlas_declare, mcp__plugin_data-atlas_agent-skills__atlas_import_catalog, mcp__plugin_data-atlas_agent-skills__atlas_add_sources, mcp__plugin_data-atlas_agent-skills__atlas_add_datasets, mcp__plugin_data-atlas_agent-skills__atlas_map, mcp__plugin_data-atlas_agent-skills__atlas_plan, mcp__plugin_data-atlas_agent-skills__atlas_plan_reviews, mcp__plugin_data-atlas_agent-skills__atlas_record_verdicts, mcp__plugin_data-atlas_agent-skills__atlas_find, mcp__plugin_data-atlas_agent-skills__atlas_about, mcp__plugin_data-atlas_agent-skills__atlas_query, mcp__plugin_data-atlas_agent-skills__atlas_schema
---

# Build a data atlas

You orchestrate. Tools do exact work. Subagents read sources. Never read or repeat a subagent's findings.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

Pass the `atlas_locate` project id as `project` to every build tool.

## Data safety

1. Collect metadata only: catalog metadata, source code, definitions and notes. Read or profile table data only after the user approves that read.
2. Never put a credential in a command, a file, a tool argument or a subagent prompt. If a step needs a credential, the user supplies it outside this session.
3. The user runs the export of catalog metadata, or approves the exact command before you run it.

## Steps

1. Call `atlas_locate` with your working directory's absolute path. Never ask the user for the project id.
2. Call `atlas_progress` to see what the atlas holds.
3. Declare the systems and codebases. Propose the list, ask the user to confirm it, and call `atlas_declare`. A statement names each thing by its key, in the form that the tools print, such as `system:shop` or `codebase:etl`. A key holds a bare name: lowercase words joined by `-`. If the user uses another name for a system or codebase, such as an acronym, add a name statement with it. Set `origin` to who stated them, `content` to their words, `agent` to Claude and `model` to your model name.
4. Import catalog metadata. The user exports one rows file per system, or approves the export command. Call `atlas_import_catalog` per rows file. Refused: fix the named lines.
5. Add sources. For each declared system or codebase with files, call `atlas_add_sources` with its key, its root directory and the patterns of files that hold logic about data: SQL, transformation code, job definitions, data access code, schema definitions, and notes such as glossaries and data dictionaries. Leave out tests, generated files and vendored code unless the user asks for them.
6. Declare the concepts that the glossaries and notes define. Read those notes, propose each concept with its definition as the note writes it, ask the user to confirm, and declare the confirmed concepts with `atlas_declare`, with the user's words as `content`.
7. Plan. See Planning.
8. Extract. Start one extractor subagent per batch with task kind `extract` (see Subagents). When they finish, call `atlas_progress`. Repeat until no extract batch is open. Then, for each batch that `atlas_progress` lists under `retry extract batch`, start one verifier subagent with task kind `extract`. The verifier retries each failed extract task of the batch once.
9. Review. Call `atlas_plan_reviews`. A review task keeps the batch of its extract task. Start one verifier subagent per open review batch, until no review batch is open.
10. Give fields a meaning.
   1. List the datasets and field names with `atlas_find`, `atlas_about`, `atlas_schema` and `atlas_query`. `atlas_about` on a system lists its datasets, and on a dataset its fields.
   2. Propose a short list of concepts for the field names that no declared concept covers, each with a definition. Ask the user to confirm, correct or extend it. Declare the confirmed concepts with `atlas_declare`, with the user's words as `content`. Declare a concept relation when the user states one.
   3. Call `atlas_add_datasets` for each system.
   4. Repeat steps 7 to 9.
11. Report. Call `atlas_progress` and give the user its task counts, each failed task with its last problems, and the claim counts by state. Superseded is not failed. Do not list claims. Contested claims: the atlas-lookup skill, or Decisions of the user.

To refresh an atlas:

1. Run step 2, and step 4 for each system whose catalog changed.
2. Run step 5 again with the same keys, roots and patterns. Changed files wait for a plan. Gone files make their claims stale.
3. Run steps 7 to 9 for the changed documents, then step 10.3 and steps 7 to 9 again, then step 11.

## Planning

You decide the batches and the slices.

1. Call `atlas_map`. It lists each document that waits for a plan, with its line count and what it is about.
2. For each root with code, read its structure with the repo-tree skill. Read the dependencies between files: imports, the tables that SQL reads and writes, and the config that names jobs.
3. Group files that depend on each other into one batch, in the order a reader needs them: a model before the code that uses it, a source table's SQL before the SQL that reads it. One agent works one batch.
4. Cut a long file into slices at the borders of its functions, classes or statements. Each slice must make sense alone. Keep a short file whole.
5. Keep each batch small enough for one agent to finish with a clear context. Make more batches for more parallel agents.
6. Call `atlas_plan` with the batches. Each document that you name needs every non-blank line in exactly one slice. A document that you leave out waits for a later plan. Refused: fix the listed problems and call it again.

## Decisions of the user

When the user decides a contested claim, or confirms or rejects a claim, call `atlas_record_verdicts` with one judgment for each claim and `person` set to the user's name. To list the contested claims, select them from the claim table with `atlas_query`, with the state as a parameter: `select id from claim where state = :state` with `parameters` `{"state": "contested"}`.

## Subagents

Start a subagent with the Agent tool. The extractor is `data-atlas:atlas-extractor`. The verifier is `data-atlas:atlas-verifier`. Start several in one message to run them in parallel.

1. The prompt of a subagent holds only the project id, the task kind, the model name and the batch. The extractor's model name is `haiku`. The verifier's model name is `opus`.
2. Start one subagent per open batch, at most eight at a time. A subagent stops when its batch has no task left.
3. A subagent's final message is one line of counts. Do not ask for more. Take the state of the atlas from `atlas_progress`.
4. Claimed or judging tasks left after every subagent finished were abandoned. Tell the user. Start a subagent for that batch after the `lease` time.
5. A submission keeps its good findings. A refusal of the others uses one attempt. After the attempt limit the task is done if it kept any finding, and fails if not. A failed extract task gets one retry by the verifier (step 8). A task that fails again, or a failed review task, stays failed: report it, and do not retry it.
