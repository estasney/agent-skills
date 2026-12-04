# Build or refresh the atlas

Only after the user asked for a build in this turn and said go to the estimate. You orchestrate. Tools do exact work. Subagents read sources. Never read or repeat a subagent's findings.

Pass the `atlas_locate` project id as `project` to every build tool.

## Data safety

1. Collect metadata only: catalog metadata, source code, definitions and notes. Read or profile table data only after the user approves that read.
2. Never put a credential in a command, a file, a tool argument or a subagent prompt. If a step needs a credential, the user supplies it outside this session.
3. A catalog export is the user's. Never run one yourself.

## Steps

The systems and codebases are the tracked ones. The concepts are the ones the user declared.

1. Call `atlas_tracked` and `atlas_progress` to see what the atlas tracks and holds. Nothing tracked: tell the user to add a repo or a source first. A repo is tracked and no source: track its databases first (Databases in `SKILL.md`). `atlas_plan` refuses a repo file while no source exists.
2. Call `atlas_read_tracked`. It reads the files of each tracked repo and imports the rows file of each tracked source that has one. A line that says a rows file is missing: tell the user, and go on. A line that says the file patterns of a repo are not set: set them as File patterns in `SKILL.md` says, then call `atlas_read_tracked` again with that repo's key in `keys`.
3. Plan. See Planning.
4. Extract. Run the workers with task kind `extract` (see Subagents) until `atlas_progress` lists no open extract batch. Then, for each batch that `atlas_progress` lists under `retry extract batch`, run one verifier with task kind `extract`. The verifier retries each failed extract task of the batch once.
5. Review. Call `atlas_plan_reviews`. A review task keeps the batch of its extract task. Run verifiers with task kind `review` until no review batch is open.
6. Give fields a meaning. Skip this step when `atlas_tracked` lists no concept.
   1. Call `atlas_add_datasets` for each tracked system.
   2. Repeat steps 3 to 5. Plan only the dataset renderings: a file that failed earlier in this build waits for the next build.
7. Report. Call `atlas_progress` and give the user its task counts, each failed task with its last problems, and the claim counts by state. Superseded is not failed. Do not list claims.

A refresh is the same steps. Changed files wait for a plan, and so do files whose extract tasks all failed. Gone files make their claims stale. Unchanged files cost nothing.

## Planning

You decide the batches and the slices.

1. Call `atlas_map`. It lists each document that waits for a plan, with its line count and what it is about. Nothing listed: no extract is needed, go on with Review.
2. For each root with code, read its structure with the repo-tree skill. Read the dependencies between files: imports, the tables that SQL reads and writes, and the config that names jobs.
3. Group files that depend on each other into one batch, in the order a reader needs them: a model before the code that uses it, a source table's SQL before the SQL that reads it. One worker works one batch.
4. Cut a long file into slices at the borders of its functions, classes or statements. Each slice must make sense alone. Keep a short file whole.
5. Keep each batch small enough for one worker to finish with a clear context.
6. Call `atlas_plan` with the batches. Each document that you name needs every non-blank line in exactly one slice. A document that you leave out waits for a later plan. Refused: fix the listed problems and call it again.

## Subagents

Start a subagent with the Agent tool. The extractor is `data-atlas:atlas-extractor`. The verifier is `data-atlas:atlas-verifier`.

1. The prompt of a subagent holds only the project id, the task kind, the model name and one open batch. The extractor's model name is `haiku`. The verifier's model name is `opus`.
2. A worker pulls the tasks of its batch until none is left. The build does not depend on how many run at once: start as many as the harness allows, one is enough. Each time a worker finishes, call `atlas_progress` and start a worker for the next open batch that no worker holds. Stop when no batch of the kind is open.
3. A subagent's final message is one line of counts. Do not ask for more. Take the state of the atlas from `atlas_progress`.
4. Claimed or judging tasks left after every worker finished were abandoned. Tell the user. Start a worker for that batch after the `lease` time.
5. A submission keeps its good findings. A refusal of the others uses one attempt. After the attempt limit the task is done if it kept any finding, and fails if not. A failed extract task gets one retry by the verifier (step 4). A task that fails again, or a failed review task, stays failed: report it, and do not retry it.

## Decisions

When the user decides a contested claim, or confirms or rejects a claim, call `atlas_record_verdicts` with one judgment for each claim and `person` set to `user`. To list the contested claims, select them from the claim table with `atlas_query`, with the state as a parameter: `select id from claim where state = :state` with `parameters` `{"state": "contested"}`.
