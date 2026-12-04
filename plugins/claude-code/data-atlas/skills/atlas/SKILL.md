---
name: atlas
description: The data atlas, for any plain ask about it. Use to add or track a repo, a source or database, or a concept ("add my billing repo", "add source warehouse", "add concept churn, a customer who ended a subscription"); to list what is tracked; to stop tracking; to estimate, build or refresh the atlas; to find concepts; and for questions about data - where a column comes from, which process fills a table, which columns a service needs, which upstream systems are in use, which columns hold the same data, which filters a query needs - or to write SQL from the atlas.
argument-hint: "[ask]"
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_locate, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_repo, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_source, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_tracked, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_untrack, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_estimate, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_tracked, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept_candidates, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_declare, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_progress, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_add_datasets, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_map, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_plan, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_plan_reviews, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_record_verdicts, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_find, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_about, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_upstream, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_downstream, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_rules, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_query, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_schema
---

# Data atlas

An atlas holds cited claims about data. The user speaks plainly and never names a tool or a skill. You map the ask to one action.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

## Rules

1. Adding only tracks. It is one database write: no file read, no model pass, no spend.
2. Never start a build unless the user asked for a build in this turn.
3. Before a build, call `atlas_estimate`, show its lines, and wait for the user's go.
4. An unclear ask: ask one short question. Never guess a build.
5. Never ask the user to run a command, edit a file or restart.
6. Build tools take `project`: call `atlas_locate` once with your working directory's absolute path. Never ask for the id.
7. Never ask who is responsible for a repo or source. Pass `owner`, free text, only when they say it.

## Routing

| The user asks | Action |
|---|---|
| Add a repo ("add my billing repo") | Resolve the path (Repos), then `atlas_track_repo` with `path`. Pass `name` only if the user gives one, `patterns` only if they name files, `owner` only if they say who is responsible ("add billing repo, owner payments team"). |
| Add a source or database ("add source warehouse") | `atlas_track_source` with `name`. Pass `catalog_path` only if the user gives a catalog rows file, `owner` only if they say who is responsible. |
| Add a concept ("add concept churn, a customer who ended a subscription") | `atlas_declare` with one concept declaration, `ref` `concept:<bare name>`, `definition` and `content` the user's words, `origin` `user`, `agent` Claude, `model` your model name. |
| A name the user uses for a tracked thing | `atlas_declare` with a name statement. |
| What is tracked? | `atlas_tracked`. Show its lines. |
| Stop tracking | `atlas_untrack` with the key. Say that its claims stay. |
| How much to build? | `atlas_estimate`. Show its lines. |
| Build, refresh | Read `build.md` in this skill's directory and follow it. |
| Find concepts | Find concepts, below. |
| Contested claims, or the user decides a claim | Decisions in `build.md`. |
| A question about data, SQL from the atlas | Read `answer.md` in this skill's directory and follow it. |

## Repos

1. A path the user gives: use it.
2. A name without a path: with the shell, list the directories in the working directory and one level below whose name holds the name. Never search the whole home directory.
3. One fits: use it. Several or none: ask which path.

## Find concepts

Only when the user asks.

1. Call `atlas_concept_candidates`.
2. Tell the user that turning the list into concepts costs one small model pass. Wait for the go.
3. Read the listed glossary-like files. A line that is not an absolute path names a document of the atlas outside the tracked repos: ask the user where the file is, or leave it out.
4. From the files and the word list, propose concept names with definitions.
5. The user picks. Declare the picked concepts with `atlas_declare`, with the user's words as `content`.
