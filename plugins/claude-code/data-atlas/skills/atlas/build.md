# Build or refresh the atlas

Only after the user asked for a build in this turn. The build runs to its report without a question. You orchestrate. Tools do exact work. Subagents read sources. Never read or repeat a subagent's findings.

Pass the `atlas_locate` project id as `project` to every build tool.

## Data safety

1. Collect metadata only: catalog metadata, source code, definitions and notes. Read or profile table data only after the user approves that read.
2. Never put a credential in a command, a file, a tool argument or a subagent prompt. If a step needs a credential, the user supplies it outside this session.
3. A catalog export is the user's. Never run one yourself.

## Steps

The systems and codebases are the tracked ones. The concepts are the declared ones.

1. Call `atlas_tracked` and `atlas_progress` to see what the atlas tracks and holds. Nothing tracked: tell the user to add a repo or a source first, and stop. No concept declared: declare the concepts first (Concepts in `SKILL.md`, steps 1 to 4).
2. Call `atlas_read_tracked`. It reads the files of each tracked repo and imports the rows file of each tracked source that has one. A line that says a rows file is missing: keep it for the report, and go on. A line that says the files of a repo are not chosen: choose them as Files in `SKILL.md` says, then call `atlas_read_tracked` again with that repo's key in `keys`.
3. Finish step 2 for every tracked repo and source before you plan or extract. Material that is not read is not in the plan, and the extract misses it. `atlas_map` and `atlas_plan` refuse while a tracked thing has sources that are not read, and name each one with its step: do that step, then plan again. Never start a worker before the plan is accepted.
4. Map the connections (Connections in `SKILL.md`), unless `atlas_tracked` lists a connection for each tracked source that the repos use and nothing was added since. Every task gets the map, so do this before a worker starts.
5. Survey. For each tracked repo, call `atlas_survey`. A repo without a picture, or with files that the survey counts in no part, gets its picture now, as Picture in `SKILL.md`, steps 2 and 3, says. Do not wait for the user: the setup questions of the survey go into the report.
6. Plan. See Planning.
7. Extract. Run the workers with task kind `extract` (see Subagents) until `atlas_progress` lists no open extract batch. Then, for each batch that `atlas_progress` lists under `retry extract batch`, run one verifier with task kind `extract`. The verifier retries each failed extract task of the batch once.
8. Review. Call `atlas_plan_reviews`. A review task keeps the batch of its extract task. Run verifiers with task kind `review` until no review batch is open.
9. Give fields a meaning. Skip this step when `atlas_tracked` lists no concept.
   1. Call `atlas_add_datasets` for each tracked system.
   2. Repeat steps 6 to 8.
10. Infer. No part of it waits for the user.
   1. Call `atlas_infer`. It states the joins that field names and primary keys show, without a model.
   2. Match the declared concepts: Match concepts in `SKILL.md`, without proposals. The readers declare concepts, and two files can declare one concept under two names.
   3. Call `atlas_add_datasets` for each tracked system.
   4. Call `atlas_plan_inference`. It plans one infer task for each dataset rendering, in one batch for each namespace.
   5. Run reasoners for each open infer batch (see Subagents), until no infer batch is open.
   6. Call `atlas_infer` again. Repeat until it states nothing new. Joins that reasoners state can complete others.
11. Report. See Report.

A refresh is the same steps. Changed files wait for a plan. Gone files make their claims stale. Unchanged files cost nothing.

## Report

Call `atlas_build_report`. Give its text to the user in one message, in plain words, in its order. Do not list claims. Add to its setup questions at most two of your own, from Concepts step 4 in `SKILL.md`. Nothing in the message waits: the user can answer a question at any time.

When the user answers an open question of the connections, resolve it as in Connections, steps 2 to 5. If `atlas_map_connections` then says that units wait to be extracted again, run this build once more: it reads only those units.

## Planning

You decide the batches and the slices.

1. Call `atlas_map`. It lists each document that waits for a plan, with its line count, what it is about and, for a file of a repo, its part. A document that is planned in part also lists its waiting lines. Nothing listed: no extract is needed, go on with Review. With a line that starts with `budget:`, plan only the documents above that line, in one call of `atlas_plan`. The documents below it wait for the next build.
2. For each root with code, read its structure with the repo-tree skill. Read the dependencies between files: imports, the tables that SQL reads and writes, and the config that names jobs. For SQL files, read in place of the repo-tree skill the objects that each file creates and the objects that it uses, and group the files by them: a file that creates a table, a view or a routine goes before and with the files that use it.
3. Group files that depend on each other into one batch, in the order a reader needs them: a model before the code that uses it, a source table's SQL before the SQL that reads it. This holds also across parts. Where no dependency crosses parts, a batch holds the files of one part, and a part that holds shared logic comes before the parts that call it. One worker works one batch.
4. Cut a long file into slices at the borders of its functions, classes or statements. Each slice must make sense alone. Keep a short file whole.
5. Keep each batch small enough for one worker to finish with a clear context.
6. Call `atlas_plan` with the batches. Each document that you name needs every waiting non-blank line in exactly one slice, and no slice over a line that is not waiting. A document that you leave out waits for a later plan. It refuses a plan while a waiting file of a tracked repo belongs to no part: do step 5 for that repo. Refused: fix the listed problems and call it again.

## Subagents

Start a subagent with the Agent tool. The extractor is `data-atlas:atlas-extractor`. The verifier is `data-atlas:atlas-verifier`. The reasoner is `data-atlas:atlas-reasoner`.

1. The prompt of a subagent holds only the project id, the task kind, the model name and one open batch. The extractor's model name is `haiku`. The verifier's model name is `opus`. The reasoner's model name is `sonnet`, and its task kind is always `infer`.
2. A worker pulls the tasks of its batch until none is left. The build does not depend on how many run at once: start as many as the harness allows, one is enough. Each time a worker finishes, call `atlas_progress` and start a worker for the next open batch that no worker holds. Stop when no batch of the kind is open. Never start two workers on one batch: two workers with one agent name and one model in one batch get the same task.
3. A subagent's final message is one line of counts. Do not ask for more. Take the state of the atlas from `atlas_progress`.
4. Claimed or judging tasks left after every worker finished were abandoned. Tell the user. Start a worker for that batch after the `lease` time.
5. The verifier never reviews an inferred claim. An inferred claim rests on other claims, and it leaves force when one of them does.
6. A submission keeps its good findings. A refusal of the others uses one attempt. After the attempt limit the task is done if it kept any finding, and fails if not. A failed extract task gets one retry by the verifier (step 7). A task that fails again, or a failed review task, stays failed until the user asks for a retry (see Failed tasks).

## Failed tasks

A failed task keeps the claims of the work that finished. Never call `atlas_reset` to clear a failed task.

1. To show why a task failed, select its refusals with `atlas_query`: `select attempt, worker_model, problems from refusal where task = :task order by id` with `parameters` `{"task": <task id>}`. Each refused submission has one row.
2. Only when the user asks for a retry, or agrees to one, call `atlas_requeue_failed`. Pass `tasks` to retry only some. The tasks wait again in their batches with fresh attempts and the verifier's retry.
3. Then do steps 7 and 8 again, and report as in step 11.

## Decisions

When the user decides a contested claim, or confirms or rejects a claim, call `atlas_record_verdicts` with one judgment for each claim and `person` set to `user`. To list the contested claims, select them from the claim table with `atlas_query`, with the state as a parameter: `select id from claim where state = :state` with `parameters` `{"state": "contested"}`.
