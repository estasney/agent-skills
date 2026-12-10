---
name: atlas
description: The data atlas, for any plain ask about it. Use to add or track a repo, a source or database, or a concept ("add my billing repo", "add source warehouse", "add concept churn, a customer who ended a subscription"); to read more or less of a repo ("also the Java under core", "skip the yaml"); to list what is tracked; to stop tracking; to estimate, build or refresh the atlas; to find concepts; and for questions about data - where a column comes from, which process fills a table, which columns a service needs, which upstream systems are in use, which columns hold the same data, which filters a query needs - or to write SQL from the atlas.
argument-hint: "[ask]"
allowed-tools: mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_locate, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_repo, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_repo_files, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_file_summaries, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_source, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_documents, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_track_transcript, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_coverage, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_map_connections, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_tracked, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_untrack, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_reset, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_estimate, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_read_tracked, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept_candidates, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_declare, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept_links, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_relink, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_progress, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_add_datasets, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_survey, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_map, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_plan, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_plan_reviews, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_record_verdicts, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_find, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_about, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_upstream, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_downstream, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_rules, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_concept_matches, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_query, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_schema, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_export, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_export_gaps, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_report, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_build_report, mcp__plugin_data-atlas_agent-skills-data-atlas__atlas_copy
---

# Data atlas

An atlas holds cited claims about data. The user speaks plainly and never names a tool or a skill. You map the ask to one action.

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

## Rules

1. Adding only tracks. It writes to the database only: no build, and no spend except the file summaries (Files).
2. Never start a build unless the user asked for a build in this turn.
3. A build runs to its report without a question. Before it, call `atlas_estimate` and tell the user in one or two plain sentences which repos and how many files the build reads. Do not show tool lines or give token or cost numbers. Do not wait for an answer.
4. An ask that is not clear: ask one short question. Never guess a build. During a build, ask nothing: each question goes into the report (`build.md`, Report).
5. Never ask the user to run a command, edit a file or restart.
6. Every atlas tool but `atlas_locate` and `atlas_copy` takes `project`: call `atlas_locate` once with your working directory's absolute path, and pass the id to each tool. A tool that reads the whole atlas does not need it, and refuses an id that the atlas does not know. Never ask for the id.
7. Never ask who is responsible for a repo or source. Pass `owner`, free text, only when they say it.
8. `atlas_estimate` or `atlas_read_tracked` names a repo whose files are not chosen: choose them first (Files), then call the tool again.
9. The user never has to name a concept. The atlas declares the concepts that the summaries and the sources show. The user can add a concept, give one another name, merge two or divide one at any time (Routing).
10. The user's word that the atlas missed something is enough to look again (Missed). Never answer only that the atlas holds nothing about it.
11. The only step that waits for the user's go is `atlas_reset`, because it deletes.

## Routing

| The user asks | Action |
|---|---|
| Nothing, and `atlas_tracked` lists nothing | Say in two sentences what the atlas does: it reads repos, databases, documents and transcripts, and holds cited claims about where data comes from and what it means. Ask for a source: the path of a repo, a folder of transcripts, or a document. |
| Add a repo ("add my billing repo") | Resolve the path (Repos), then choose the files (Files). A database project, whose SQL files name no connection: state the system of the repo as Connections step 5 says. |
| Read more or less of a repo ("also the Java under core", "skip the yaml") | Change the files (Files). |
| Add a source or database ("add source warehouse") | `atlas_track_source` with `name`. Pass `catalog_path` only if the user gives a catalog rows file, `owner` only if they say who is responsible, `scopes` when the user names the parts in use ("only the sales schema of erp"), and `part_of` with the tracked source that holds it, such as the server of a database, if the user says so. Then Connections, below. |
| The kind or the product of a source ("the warehouse is PostgreSQL") | `atlas_declare` with one `system_kind` statement: `subject` the key of the source, `system_kind` the known name that fits, `product` as the user says it, `origin` `user`, `content` the user's words. |
| Add notes, a wiki export or other written text that no repo holds ("add my notes folder") | `atlas_track_documents` with the absolute `path` of the file or folder. Pass `kind` only if the user names a kind other than written text, and `owner` only if they say who is responsible. |
| Add a transcript of a meeting or an interview ("add the interview with the finance team"), or a folder of them | `atlas_track_transcript` with `path`, the file or the folder: each UTF-8 text file below a folder is one transcript, and the tool names each file it left out with the reason. Pass `speakers` for the labels the user speaks of: the person key when two labels name one person, the role, and the authority only when the user states it. The extractor names the speaker of each quote. |
| What a build read or left out ("which files were not read?") | `atlas_coverage`, with `keys` if the user names sources. Show the counts, then the parts skipped or failed with their reasons. |
| Which connection reaches which source ("the reporting engine is the warehouse", "what does this connection point at?") | Connections, below. |
| Add or change a concept ("add concept churn, a customer who ended a subscription") | Match it first (Match concepts). Unless it is the same as a declared concept, `atlas_declare` with one concept declaration, `ref` `concept:` and the name as the user says it, such as `concept:Order Value`: the atlas puts the name in its key form and keeps it as written. `definition` the user's words for what it means, left out when they give none: never write a definition yourself. `content` the user's words, `origin` `user`, `agent` Claude, `model` your model name. Then relate files to it (Concepts, steps 5 and 6). |
| Give a concept another name ("call it purchase order") | `atlas_declare` with one concept declaration: `ref` the key of the concept, `name` the new name, `origin` `user`, `content` the user's words. The key does not change. The earlier names stay names of the concept. |
| Two concepts are one ("client is the same as customer") | `atlas_declare` with one `same_as`: `merged` the concept that goes, `kept` the concept that the user keeps, `origin` `user`. |
| Undo a merge, or a judgment of the matcher | `atlas_concept` with either key shows the claim. `atlas_record_verdicts` with `rejected`, reason `not_stated`, `person` `user`. The two stay apart after that. |
| Divide a concept ("order is sales order and purchase order") | Declare each part as a concept (the row above). `atlas_declare` with one concept relation `narrower_than` for each part, `subject` the part, `other` the divided concept, `origin` `user`. Then Concepts step 6 for each part. |
| Limit how much a build reads | The user setting `atlas.run_budget_lines` in the settings file that `get_settings` names: the most lines of source text that one build extracts. It takes effect at the next start. |
| The atlas missed something ("you missed churn", "refunds are in billing/ somewhere", "there is more about X") | Missed, below. |
| A name the user uses for a tracked thing | `atlas_declare` with a name statement. |
| A glossary, a category, or where a term belongs ("churn is in the retention category", "MRR is short for monthly recurring revenue") | `atlas_declare` with the glossary, category, concept glossary, concept category, abbreviation, usage or concept relation statements that the user's words give. A system kind, a concept relation and a source kind take a known name when one fits; when none fits, the user's own name in plain words. Never a known name that says something else. |
| A fact about a thing that no statement fits ("customer 360 is a data product", "the customer table refreshes daily") | `atlas_declare` with an open form: `open_element` with the key `<kind>:<name>`, which keeps the user's name as written, `open_field` with the element, the field name and the value, or `open_relation` with two elements, or one element twice, and the kind of relation. An element can be a classification. Use a known statement when one fits. Write each kind name and field name as a short name in lowercase words. Reuse a name that the atlas holds, as `atlas_export_gaps` lists them, before writing a new one. If the result notes that a kind is close to a known kind and the user's words mean the known kind, declare it again with the known kind. Never drop a fact for lack of a type. In the export, each open field value and each open relation is an entity of its own. |
| What is tracked? | `atlas_tracked`. Show its lines. |
| Stop tracking | `atlas_untrack` with the key. Say that its claims and done tasks stay, and how many open or failed tasks it deleted. |
| Reset or clear a build ("clear the failed build", "start the build again") | Say in one sentence what `atlas_reset` deletes (tasks, relink batches, worker claims and verdicts, file summaries) and that it cannot be undone, and wait for the go. Then call `atlas_reset` and show its counts. |
| How much to build? | `atlas_estimate`. Say it as Rule 3 does. |
| Build, refresh | Read `build.md` in this skill's directory and follow it. |
| Find concepts | Find concepts, below. |
| Find concepts that are the same under other names ("are any concepts duplicates?") | Match concepts, below, without `proposals`. |
| Contested claims, or the user decides a claim | Decisions in `build.md`. |
| Export to Apache Atlas, or what the atlas lacks for it | `atlas_export`, with an absolute file path only when the user names one. Show its lines. For what is missing, `atlas_export_gaps`; read every page. |
| Which conflicts exist, or what needs a decision | `atlas_report`; read every page. Show the questions. |
| The report of the last build | `atlas_build_report`. Give its text in plain words, in its order. |
| Copy or back up the atlas ("save a copy of the atlas") | `atlas_copy` with an absolute path of a new file in a folder that exists, outside every tracked source. Show its line. |
| Where the atlas is stored, or to keep it elsewhere | The store is one SQLite file. The user setting `atlas_store` in the settings file that `get_settings` names gives its absolute path; it takes effect at the next start. A path inside a tracked source is refused. |
| A question about data, SQL from the atlas | Read `answer.md` in this skill's directory and follow it. |

## Repos

1. A path the user gives: use it.
2. A name without a path: find the repo the user means.
3. One fits: use it. Several or none: ask which path.

## Files

Summaries choose a repo's files, and the user can change the choice at any time. Never choose a file by a pattern, a wildcard, a suffix or a folder or file name: a name does not tell what a file does. Never ask the user to pick files one by one.

1. Call `atlas_track_repo` with `path`. Pass `name` only if the user gives one, `owner` only if they say who is responsible ("add billing repo, owner payments team"). If the user names the files, pass them as `files` and go to step 7: named files need no summaries, and the steps below that use summaries read the chosen files instead.
2. The result lists the file paths and names the folders it did not enter, such as tests or vendor. Call `atlas_file_summaries` with the key and `batch_tokens: 90000`: the atlas keeps each summary until its file changes, also across sessions. Pass this `batch_tokens` in every call of `atlas_file_summaries`. Each result is one page that fits one tool result: when it ends with `page N of M`, call again with the next `page` until the last, and never read file text or a saved result file yourself. The first line gives the counts. If files are left to summarize, tell the user in one line how many files a small model reads, in how many batches. Do not wait. None left: go to step 4.
3. The tool packs the files to summarize into batches by their size, so that each batch fits one small model call, and names each batch by its first and last file. Never split or merge them, and never summarize a file again that has a summary. For each batch, start `data-atlas:atlas-summarizer` with the Agent tool. Its prompt holds only the project id, the repo key, the `folder` passed to `atlas_file_summaries` if any, and the first and last file of the batch: the summarizer gets the files itself. Start the batches in parallel. Each reads its files whole, stores their summaries and returns how many it stored. The summarizer runs on a small model: never read or summarize the files yourself. When all are done, call `atlas_file_summaries` again: the summaries to choose from are the ones it lists.
4. Survey the repo and declare its picture (Picture, steps 1 to 3). Then declare the concepts and map the connections (Concepts, steps 1 to 4).
5. Choose from the summaries only: they come from each file's content. Choose the files that define or change data, such as schemas, queries, models, transformations and glossaries. Also choose each file whose summary matches a declared concept by meaning, from all summaries. Leave out a file whose summary names no data and no concept. A file without a summary, such as one not read, is not chosen; summarize it again or name it in step 7.
6. Call `atlas_track_repo` again with the same `path` and `name`, and with `files`: each a path relative to the repo's directory, as listed. Do not ask first.
7. Tell the user in a few short, plain sentences what you noticed in the repo, then what you chose because of it. Name what the summaries show, not file patterns. Do not list every file. For example: "A small model read each of the 352 files. I see a lot of SQLAlchemy ORM models in app/models/ and Alembic migrations in migrations/, so I chose those 42 files. I left out 310: mostly logging, the CLI and UI components in web/. I did not list tests/ and vendor/. Tell me to add or drop anything, at any time." Then name each declared concept that no summary matches, with an open question, such as "I found nothing about churn. Where does it live?"

The user can change the files at any time, also after a build: "also read tests/fixtures/schema.sql", "drop logging_utils.py", "summarize core/ too", "what did you leave out in etl/?". Call `atlas_repo_files` with the key. It gives the path, the chosen files and the files of the repo; pass `folder` for one folder, a folder it did not list included. Use the files the user names as they are, also in a folder it did not list. For a folder or an ask that names no file, call `atlas_file_summaries` with `folder` and `batch_tokens: 90000`, summarize the files it lists to summarize as in step 3, and choose as in step 5. To show what was left out, give the summaries of the files the user asks about, from `atlas_file_summaries`. Then do steps 6 and 7 with the full new list. For `name`, pass the part of the key after `codebase:`.

## Picture

The picture of a repo is its description and its parts. A part is a group of files with one role in the repo, such as the jobs, the models or a shared library. The plan and every reader of the build use the picture.

1. Call `atlas_survey` with the repo's key. It reads only, also before the first build. It lists the folders with their files, lines, languages and summaries, the held datasets and concepts that the text names, the other repos that name the same datasets, the parts with the count of files in no part, and the setup questions.
2. Make the parts from the folders and the summaries. Open a file only where the names and the summaries do not tell the role of a folder. Each tracked file belongs to a part: a file belongs to the part whose prefix is the longest that matches its path, and the prefix `""` covers the whole repo. A small repo can be one part. A repo whose picture exists keeps it: make parts only for the files that the survey counts in no part.
3. Declare the picture with `atlas_declare`, in one call, as statements of an agent: `agent` Claude, `model` your model name.
   1. The description of the repo, as Introduce a new repo, step 4, says, unless the repo has one. It says what the repo is for, and how it relates to the sources that the atlas holds, as the survey lists them under held datasets and other codebases.
   2. For each part, one part declaration and one description statement. The part declaration has `ref` `part:` and the repo's name and the part's name joined by `/`, and `prefixes` the folder and file paths of the part. The description statement has `subject` the part's key. It says what the part does and its role in the repo. A part that other parts call for shared logic says so. `origin` the absolute path of the repo, `content` the relative paths of the folders and files that it rests on.
   The tool refuses a prefix that belongs to another part of the repo.
4. The reply that ends the add step holds, after what Files step 7 says, in this order:
   1. The picture, short: the description of the repo, then one line for each part with its prefixes. At most ten part lines; with more, say how many parts are left out and that `atlas_survey` lists all.
   2. The setup questions of the survey.
   3. One question: which concepts the user wants the atlas to find in this repo. List the held concepts that the survey found in the text, so that the user sees what the atlas already connects. Still propose and declare concepts as Concepts says: the user never has to name one.
5. A later message of the user can correct the picture, answer a question or name concepts. Record a correction of the picture with `atlas_declare` as a statement of the user: `origin` `user`, `content` the user's words, and the description statement or the part declaration that the words give. A statement of the user wins over the statements of an agent and holds over builds. To move a prefix to another part, declare in one call first the part that gives it up, without the prefix, then the part that takes it. Record an answer on a connection as in Connections, steps 2 to 5, and an answer on a product as Routing says. A concept that the user names goes through Routing: match it first, then declare it.

## Concepts

The order is: add the repo, summarize its files, declare the concepts, map the connections, then build. No step waits for the user. Concepts can change at any later time.

1. Propose concepts from the summaries, or, when the chosen files have none because the user named them, from the chosen files: read their names, their headers and the objects they create. Propose the business things the data is about, each with a few words of meaning and how many files suggest it. Leave out concepts already declared (`atlas_tracked`).
2. Match the proposals with the declared concepts (Match concepts).
3. Declare each proposal that the matcher did not judge the same as a declared concept. `atlas_declare` with one concept declaration for each: `ref` `concept:` and the name, no `definition`, `origin` the absolute path of the repo, `content` the relative paths of at most five files that suggest it, `agent` Claude, `model` your model name. Leave the definition out: the readers take each definition from the sources, and a definition of yours would come before theirs. This is a statement of an agent. Never write `origin` `user` for it.
4. Do not ask about the setup. Map the connections (Connections). Keep at most three setup questions for the report of the build (`build.md`, Report): what the quality of the atlas depends on and the files do not show, such as how the tracked sources relate, where data lands, and config that changes what the data means.
5. Relate files to a concept that is new or changed after the files were chosen. For each tracked repo, match the concept against the summaries of all files, left-out files too. Call `atlas_file_summaries` with the key and `batch_tokens: 90000`: it gives the stored summaries, also from earlier sessions. Files left to summarize, new or changed since: tell the user how many and that summarizing them costs one small model pass. Do not wait. Summarize only those as in Files step 3. Add the matching files as in Files steps 6 and 7. The next build extracts only the added files: unchanged files cost nothing. No summary matches: ask where the concept lives, as in Files step 7. A repo whose files the user named and that has no summaries: match the concept against the chosen files' names and the objects they create instead.
6. Relate already built data to a concept that is new or changed after a build (`atlas_progress` lists done extract tasks). Never rebuild everything.
   1. Start `data-atlas:atlas-linker` with the Agent tool. Its prompt holds only the project id and the concept key. It runs on a small model, searches the files and datasets already extracted, and returns one line for each document that relates: the document, a colon and why. Do not ask first: it is cheap.
   2. Nothing relates: say so in one line.
   3. Tell the user in one line how many documents relate, with a few of them, and that extracting them again for the concept costs one small model pass on each, then one review. Do not wait.
   4. Call `atlas_relink` with the concept key and the documents. It opens only their units again, in a batch named after the concept key.
   5. Run extractors on that batch, then Review, as in steps 7 and 8 of `build.md`. Report as in step 11 of `build.md`.

## Connections

Code often shows which source a statement runs on only by the connection it uses, and defines that connection in another file, such as settings. An extract task reads one file. The map of connections tells every task what each connection reaches. Without it a task states a gap and attributes nothing, so do this before every build that reads a repo, and again when a repo or a source is added.

1. Call `atlas_tracked`: it lists the sources with their scopes and the mapped connections. No tracked repo: stop here.
2. Find how the code names its connections. From the file summaries (`atlas_file_summaries`), or from the chosen files when the repo has no summaries, read the files that define, configure or hand out connections, and a few files that run statements, to see the identifier they use: spell each identifier as the files that run statements spell it. Follow each identifier to its definition and take from it the system and the names that start its dataset paths, as many levels as the definition shows. A value that comes from the environment or a secret: never read or ask for the value, it is not known from code.
3. A connection that reaches a source that is not tracked: leave it unmapped and go on. Never map it to another source, and do not wait for the user. Its statements get a gap with cause `unknown_connection`, which the build reports at its end (`build.md`, Report): name the source there and offer to track it.
4. What the code does not show stays open: map the connection with what the code shows and leave the scope out. Do not wait for the user. Put one numbered line for each open connection, with what you know, in the report at the end of the build: "1. `<identifier>` reaches the source erp. Which parts of it?" The user can answer "all" or "not sure" at any time.
5. Call `atlas_map_connections` with one entry for each identifier: `system` the source's key, `scope` the names, outermost first, and `note` the file and line or the user's words. When two tracked repos use one identifier for different sources or scopes, make one call for each of those repos with `repo` the repo's key and that repo's entries: such a connection holds only in that repo's files. An identifier that every repo uses for the same thing needs no `repo`. A repo whose statements name no connection, such as the SQL files of a database project, runs them on one system: state it at tracking with one entry without `identifier`, `system` that source's key, and `repo` the repo's key. Every task of the repo shows it, and the workers take it for each statement that names no connection. Call `atlas_track_source` with `scopes` for each source: the parts in use that the code and the user named. Each schema that the code creates is a part in use, also a schema in which the code creates no object. Do not ask first: both only record.
6. Tell the user in one or two sentences what each connection reaches and which are open.

The user corrects a connection at any time: call `atlas_map_connections` again with that identifier, or with `forget`, and the system of a repo with an entry without `identifier` or with `forget_repo_system`, and with the same `repo` as the connection has in `atlas_tracked`, if any. A unit that was extracted before and names a connection that the call adds, changes or forgets waits to be extracted again, and the tool says how many: tell the user, and build to bring them up to date. No other unit is read again. The claims that took what that connection reaches from the map, the old gaps included, leave force at once. A change of the `scopes` of a source does the same for the connections that reach it.

## Missed

The user says that the atlas missed X, maybe in a file or area Y. Their word is the trigger: do not ask them to prove it, and never stop at "the atlas holds nothing about X".

1. Make X a concept. Call `atlas_find` with X. A declared concept that is X: use its key. Else match X (Match concepts) and declare it as in Routing, with the user's words. Do not ask first: declaring only tracks.
2. Files the user names win. For each named file or folder, call `atlas_repo_files` with the repo's key and `folder`. A named file that is not chosen: add it as in Files step 6, without a summary. A named folder: summarize its files left to summarize as in Files step 3, and add each file whose summary matches X.
3. Look past the named files as in Concepts step 5: match X against the summaries of all files, left-out files too, and add the files that match.
4. Find the extracted documents: start `data-atlas:atlas-linker` with the Agent tool. Its prompt holds only the project id, the concept key and the paths the user named. It keeps every document that the user named.
5. Tell the user in one short message what you will extract: the extracted documents to extract again for X (count and a few names), and the files added in steps 2 and 3 (count and a few names). Do not wait.
6. Extract.
   1. Extracted documents: `atlas_relink` with the concept key and the documents, then extractors on that batch and Review, as in steps 7 and 8 of `build.md`.
   2. Added files: Build as in `build.md` steps 2 to 8.
7. Report what was found: call `atlas_concept` with the key, and `atlas_about` on the things it names. Give the claims that are new, each with its citation and state.
8. Still nothing, in step 4 or after step 7: say where you looked, from the linker's `Searched` line and the summaries you matched: the repos and folders, how many summaries and extracted documents, and the names searched for. Then ask where X lives, in an open question, such as "Which file, folder or table holds churn?". With the answer, go back to step 2.

## Match concepts

Concepts are shared by all repos and sources. The matcher records how two declared concepts relate. No step waits for the user.

1. Call `atlas_concept_matches` with each concept as `proposals`, `name` and `definition`. To find duplicates among the declared concepts, such as when the user asks, call it without `proposals`.
2. No candidate: go on. Else start `data-atlas:atlas-matcher` with the Agent tool. Its prompt holds the project id, the model name `haiku` and the tool's output. It runs on a small model: never judge the pairs yourself.
3. Tell the user in one short message the counts by answer and each pair that the matcher judged the same. Do not wait for an answer. The user can undo a judgment at any time: reject its claim with `atlas_record_verdicts`. `atlas_concept` shows the claim.
4. For a proposal that the matcher judges the same as a declared concept, declare no new concept. Record a name with `atlas_declare`: `subject` the declared concept, `name` the proposal, `agent` Claude, `model` your model name, as Introduce a new repo step 4 does it, with `origin` `atlas-matcher` and `content` the matcher's line for the pair. For the other answers of a proposal, `unclear` included, record nothing now: once the proposal is a declared concept, the match step of the build (`build.md`, step 10) records the relation.

## Introduce a new repo

After you add a repo, tell the user what it is. Never open with what the atlas lacks, such as "no concepts yet".

1. Read the repo's README, or its top-level docs or package description if it has no README. Read at most three files.
2. If no file says in words what the repo is, list its top-level folders and the kinds of its files, and read at most three files that its folder names point to, such as a schema script or a main module. The description comes from what the files show.
3. Say in one or two sentences what the repo is and what it is used for.
4. Record that with `atlas_declare`: one description statement with `subject` the repo's key, `agent` Claude, `model` your model name. From a file that says it: `text` copied from the file, `origin` the file's absolute path, `content` the copied text. From what the files show: `text` your sentences, `origin` the repo's absolute path, `content` the relative paths of the files that you read. Ask the user in one short question only when the files show nothing about the repo.
5. Name three to five candidate concepts that the files suggest, each with a few words of meaning. Do not declare them.
6. Offer two next steps: declare any of the candidates, or find more concepts (Find concepts).

## Find concepts

Only when the user asks.

1. Call `atlas_concept_candidates`.
2. Tell the user that a small model reads the listed files. Do not wait.
3. Read the listed glossary-like files. A line that is not an absolute path names a document of the atlas outside the tracked repos: ask the user where the file is, or leave it out.
4. From the files and the word list, propose concept names, each with a few words of meaning for the matcher.
5. Match the proposals (Match concepts) and declare the new ones as Concepts step 3 says. Show the list in one short message. The user can change or remove any.
