---
name: atlas-build
description: Build or refresh a data atlas - a git repository of cited claims about data systems, datasets, fields, processes, lineage, rules and meanings, collected from catalog metadata and source code by extractor and verifier subagents. Use when asked to build, extend, refresh or verify an atlas, or to collect lineage, column origins or filter rules across systems and codebases.
argument-hint: "[atlas directory]"
allowed-tools: mcp__plugin_data-atlas_agent-skills__atlas_progress, mcp__plugin_data-atlas_agent-skills__atlas_claim_task, mcp__plugin_data-atlas_agent-skills__atlas_submit_findings, mcp__plugin_data-atlas_agent-skills__atlas_submit_judgments, mcp__plugin_data-atlas_agent-skills__atlas_find, mcp__plugin_data-atlas_agent-skills__atlas_about, mcp__plugin_data-atlas_agent-skills__atlas_query, mcp__plugin_data-atlas_agent-skills__atlas_schema
---

# Build a data atlas

You orchestrate. Scripts behind the atlas tools do the exact work. Subagents read the sources. You talk to the user, start the tools and the subagents, and report. You never read a subagent's findings and you never repeat them.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

Pass the atlas directory as `atlas_dir` to every atlas tool.

## Data safety

1. Collect metadata only: catalog metadata, source code, definitions and notes. Do not read table data and do not profile a table unless the user approves that read first.
2. Never put a credential in a command, a file, a tool argument or a subagent prompt. If a step needs a credential, the user supplies it outside this session.
3. The user runs the export of catalog metadata, or approves the exact command before you run it.

## Steps

1. Locate the atlas directory. Use the argument if it names one. Otherwise ask the user. An atlas directory holds `claims/`, `verdicts/` and `readings/`. If the directory does not exist, create it and run `git init` in it. The atlas is its own git repository. The tools create and ignore `.work/`.
2. Call `atlas_progress` to see what the atlas already holds.
3. Declare systems and codebases with the user. A system is a deployed data store or application. A codebase is a repository or service that the organization writes. Propose the list, ask the user to confirm it, and call `atlas_declare` with the declarations. Set `origin` to who stated them and `content` to their words. Set `agent` to Claude and `model` to your model name.
4. Import catalog metadata. Read the description of `atlas_import_catalog` for the rows file format. One rows file holds the catalog of one system. Ask the user to export the metadata of each system into its own rows file, or to approve the export command. Then call `atlas_import_catalog` once for each rows file. The tool keeps a copy of the file in the atlas directory, and it plans extract tasks for views and routines with defining SQL. If the tool refuses a file, it names the bad line. Fix the file or ask the user to fix the export.
5. Add sources. For each declared system or codebase with files, call `atlas_add_sources` with `home` set to its key as the tools print it, its root directory and the file patterns that hold logic about data: SQL, transformation code, job definitions, data access code, schema definitions. Leave out tests, generated files and vendored code unless the user asks for them. The tool plans one extract task per unit.
6. Extract. Start extractor subagents in parallel (see below) with task kind `extract`. When they finish, call `atlas_progress`. Start more until no extract task is pending.
7. Review. Call `atlas_plan_reviews`. Start verifier subagents with task kind `review` until no review task is pending.
8. Give fields a meaning.
   1. Find the business ideas that the datasets store. Use `atlas_find`, `atlas_query` and `atlas_schema` on the index to list datasets and field names.
   2. Propose a short list of concepts with a definition each. Ask the user to confirm, correct or extend it. Declare the confirmed concepts with `atlas_declare`, with the user's words as `content`. Declare a concept relation when the user states one.
   3. Call `atlas_add_datasets` for each system. It plans one extract task per dataset, on a rendering of its fields.
   4. Repeat steps 6 and 7.
9. Report. Call `atlas_progress`. Give the user:
   1. Task counts by kind and state.
   2. Each failed task with its last problems.
   3. The contested claims. Query them with `atlas_query` and show them one line each.
   4. Claim counts by state.
10. Commit. In the atlas directory, add `claims/`, `verdicts/`, `readings/` and `.gitignore`, and commit with a message that names the systems and codebases that this run covered.

To refresh an atlas, run step 2, then step 4 for each system whose catalog changed, then steps 5 to 10. A new import of a system makes the claims of its earlier import stale. A file that changed gets new units. Planning is idempotent, so a unit that did not change gets no second task.

## Subagents

Start a subagent with the Agent tool. The extractor is `data-atlas:atlas-extractor`. The verifier is `data-atlas:atlas-verifier`. Start several in one message to run them in parallel.

1. The prompt of each subagent holds only three values: the atlas directory, the task kind, and the model name. The extractor's model name is `haiku`. The verifier's model name is `opus`.
2. Each subagent claims and completes up to five tasks, then stops. Start one subagent for each five pending tasks, and at most eight at a time.
3. A subagent's final message is one line with the count of tasks done and failed. Do not ask for more.
4. A failed task stays failed. Show it in the report. Do not retry it yourself.
