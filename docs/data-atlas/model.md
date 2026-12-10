# data-atlas: model

## 1. Purpose
1. An organization has many data systems. Agents collect knowledge about the data from catalogs, code and notes.
2. Each fact names its source. A stronger agent or a person can check it.
3. Agents use the collected knowledge to answer questions about data and to write correct queries.
4. The atlas must answer these questions: which columns a service needs, where a column comes from, which process populates a table, partial traces and renames, which upstream systems are in use, which columns hold the same data under different names, and which filters a query must apply.
5. These questions test the model. The model does not contain a special case for one of them.

## 2. Principles
1. The domain model is a set of Pydantic types written by hand. A record that does not parse into these types does not enter the atlas. A stored claim that this version does not parse stays in the store and is read as an unrecognized claim (section 5.1).
2. Each handoff between two models is an interface with a type. The receiver parses the input. Bad input is refused with a list of problems. Bad input never becomes a record.
3. An agent never returns free text as a result. A field that needs a judgment is a reference to a declared thing or a name of a list (section 4.6).
4. A field is free text only where it copies the source: a name, a description, a definition, an expression, a data type, a quote.
5. Known names come from standards where one exists: OpenLineage for transformations, SKOS for meaning matches.
6. The atlas gives no score and no level to a claim. It has no measurement for one. A claim has a state that its verdicts and readings decide. A claim is defended by its support: the sources that state it and the verdicts on it (section 15.2). Where one answer must come first, a stated rule of precedence orders the claims (section 15.4).
7. Records are append-only. A claim is never edited. A verdict, a reading or a new claim follows it.
8. Scripts do exact work. Agents do only the work that needs reading and judgment.
9. A model of the small tier extracts. A model of the top tier verifies. The verifier reads the source before it sees a claim.
10. Tokens are a cost. A worker gets its input from a tool and sends its result to a tool. Tool results are short lines of text.
11. A rule that needs no judgment is a check or a step of a tool. A model can skip a sentence of a template, and it cannot skip a check of a tool. A template states only what a model must judge.

## 3. Things and keys
1. A thing has a typed reference. The reference shows the container of the thing.
2. A record stores a reference as an object. An agent writes it as its key. Each reference type parses its key.
3. A key is the kind, a colon, a bare name, and more names after `/`. Example: `field:crm/public/customer/email`.
4. A bare name is a name that a key holds whole: the name of a system, a codebase, a concept, a rule, a glossary, a classification, the glossary and the category of a category, the codebase and the part of a part, and the system of a namespace, a dataset, a field and the home of a process. A bare name is in its key form: Unicode normal form NFC, case folded, each run of blanks, `:`, `-` and `_` one `-`, none at the ends. A key form holds no `:`. Letters, digits and other characters of any script stay. It has no prefix such as `system:`.
5. Inside a name, `%` is written `%25` and `/` is written `%2F`.
6. A tool's input schema shows each reference as one string, not as an object. Its description names the key form. It has no pattern: the server parses each key and states each problem in words.
7. A key whose kind is not a known kind is the key of an open element: `<kind name>:<name>` (section 4.7). Inside the kind name, `%` is written `%25`, `/` is written `%2F` and `:` is written `%3A`.
8. A key without a colon is refused. The problem names the key forms.
9. A boundary accepts a bare name as written, with blanks, capitals, `:`, `-` and `_`, and puts it in its key form. One mechanism makes the key form of every bare name. The key form and the object form take a bare name the same way.
10. A boundary drops the blanks at the ends of every other name of a key, as the object form drops them. The other letters of such a name stay as written.
11. Two written forms that give one key are one element. Two written names that give one key form, such as two spellings that case folding joins, are one thing.
12. A declaration of a system, a codebase, a concept or a rule keeps the name as written when it differs from the key form. The result of `atlas_declare` carries a note when the declaration writes a name and the key already holds another name that somebody wrote: it gives the key and both names. A declaration that writes no name gets no note. One pair of names gets one note in each call. Each name that a declaration in force writes, of a system, a codebase, a concept, a rule or an open element, is a name of its element: the searches by name find the element by each such name, not only by the name of its oldest declaration.
13. A bare name that holds nothing once blanks, `:`, `-` and `_` are dropped is refused. The problem says so and asks for a name with a letter or a digit. A bare name that the caller writes with the kind of its own element, a colon and a character that is not blank is refused too. The kind of its own element is the kind that the name is for: the system for the system of a namespace, a dataset or a field, the glossary for the glossary of a category, and the category for the name of a category. Another kind word before a colon is a part of the name. The problem names the prefix, and the key gives the corrected key without it. The check runs only on a name that a caller writes. A stored key is read as stored, so it never meets the check (item 16).
14. A key that still cannot be read is refused. The problem states the key form, then the key form in words, then what breaks it in words. No message of the parsing library reaches a worker. When the server can make a key that reads, the problem also gives that corrected key. The server makes it by writing the kind in lower case, dropping the prefix of the kind of its own element from the first name, writing a lone `%` as `%25`, writing an escape in upper case, dropping an empty name, or joining the names of a kind that holds one name with `%2F`. A problem about a `/` inside a name names `%2F`. A corrected key drops no other part of a name.
15. A reference written as an object and the same reference written as a key give one problem. The key adds the key form in words before it.
16. A stored key and a stored bare name are read as written, whatever characters they hold. A key in the form that stores already hold reads as before. Every key that the server stores or prints reads back to the same reference.
17. The earlier keys are the keys that the store held when the table `earlier_key` was made, of each kind whose key holds a bare name. No later write adds an earlier key. A store that the current version made has no earlier key. A written name means the element of the first of its earlier forms whose key is an earlier key, else the element of its key form. The earlier forms are, in this order, the earlier concept form that kept `:`, and the slug of the earlier tracking and bare names. The slug is lowercase letters and digits, with each other run one `-`. The name of an earlier key is its own first earlier form, so its printed key reads back to it. The key form is not checked against the store, so a store without earlier keys gives each name its key form, whatever the store holds and in whatever order and grouping the calls come. The rule holds for each bare name, and so for each key that holds one. Each tool call reads the earlier keys once, before the tool reads its arguments.
18. A person name follows its own form (section 8.4).

| Thing | Meaning | Container | Key form |
|---|---|---|---|
| System | A deployed data store or application that holds data. | none | `system:<system>` |
| Codebase | A repository or service that the organization writes. | none | `codebase:<codebase>` |
| Dataset | A collection of records that share fields. | System | `dataset:<system>/<names>` |
| Field | One named value in the records of a dataset. | Dataset | `field:<system>/<dataset names>/<field>` |
| Process | A unit of logic that runs and reads or writes data. | System or Codebase | `process:<home key>/<names>` |
| Concept | A business idea, apart from where it is stored. The term of a glossary. | none | `concept:<concept>`, the name in its key form (item 4) |
| Rule | A condition on data. | none | `rule:<rule>` |
| Glossary | A vocabulary for one domain. | none | `glossary:<glossary>` |
| Category | A group of terms in one glossary. | Glossary | `category:<glossary>/<category>` |
| Classification | A label that a person puts on terms and assets, such as personal data. | none | `classification:<classification>` |
| Open element | A thing of a kind that no known kind fits (section 4.7). | Its home, when it names one | `<kind name>:<name>` |
| Part | A group of files of a codebase with one role in the source (section 4.11). | Codebase | `part:<codebase>/<part>` |

The path of a process follows one rule:
1. A process in a database: its qualified name there, split at the dots. The home is the system.
2. A process in code: each segment of the file's path relative to the codebase as its own name, then the names of the function or class. The home is the codebase. No segment is escaped with `%2F`.
3. A file that runs as a whole: the segments of its path alone.
4. A routine that a file creates in a database is a process in the database. Its home is the system, as in item 1. A SQL file defines no function or class in code. When a finding declares a process whose home is a codebase and whose path continues after the path of a SQL file, and the repo of the file has a system, the boundary stores the process with that system as home and the rest of its path, split at the dots, as path. Each mention of it in the same submission is stored the same way. The result carries a note with the key that it stored. When the repo has no system, the finding stays as written.

## 4. Statements
A statement can mention only declared things. A declaration needs its container to be declared. A submission that declares an element whose key path holds a container that no claim declares states the container itself (section 19.5).

| Statement | What it says | Lists (section 4.6) | Question it answers |
|---|---|---|---|
| Declaration | A thing exists. One type per kind of thing. A field declaration can give the data type, whether the field can be null, and its default value. A concept declaration can give its definition and its name as written. A system, codebase or rule declaration keeps its name as written when its key was written in another form (section 3, item 12). A rule declaration gives its description and an optional expression. | none | What exists, and its type. |
| Name | A name that people or systems use for a thing. | none | Find a thing by another name. |
| Description | What the source says a thing is. | none | What a thing is. |
| Derivation | A dataset or field gets data from another, with the process and expression where known. One statement per source. | transformation (open) | Where data comes from. Renames. Partial inputs. Upstream systems. |
| Access | A process reads or writes a dataset or field. | mode | Which process populates a table. Which columns a service needs. |
| Meaning | A dataset or field stores a concept. A `narrower` match can give the condition that selects the part. | match | Which columns hold the same data. |
| Concept relation | One concept relates to another by one kind of section 4.1. | relation (open) | How concepts relate. |
| Glossary declaration | A glossary exists, with its name. | none | Which vocabularies exist. |
| Category declaration | A category of the glossary of its key exists, with its name and an optional parent category. | none | How a glossary groups its terms. |
| Concept glossary | A concept belongs to a glossary. | none | Which vocabulary a concept is in. |
| Concept category | A concept is in a category. | none | How a glossary groups its terms. |
| Abbreviation | The short form of a concept's name. | none | What an abbreviation means. |
| Usage | How a concept is used. | none | How to use a term. |
| Classification declaration | A classification exists, with its name and description. | none | Which labels exist. |
| System kind | The kind of a system. | system kind (open) | How a system stores its data. |
| Owner | Who owns a system, a dataset or a codebase. | none | Whom to ask about it. |
| Primary key | The fields of one dataset, in order, that identify a record. | none | How to identify a record. |
| Foreign key | Fields of one dataset, in order, refer to fields of another dataset, in order. It can give the constraint name. | none | Which records refer to which. |
| Index | Fields of one dataset, in order, with the name of the index and whether it is unique. | none | Which values are unique. Which lookups are fast. |
| Classification assignment | A classification is on a concept, system, namespace, dataset or field, and Atlas passes it on or not. | none | Which terms and assets carry a label. |
| Relationship | Records of two datasets match on paired fields. | cardinality | How to join. |
| Rule scope | A rule applies to a system, dataset or field. Status `required`: a reader must apply it. Status `holds`: the data already meets it. A system scope can name a field: the rule then applies only to datasets with a field of that name. | status | Which filters a query must apply. |
| Formula | A concept is computed by an expression over fields and open elements, such as the parameters of a routine. | none | How a metric is computed. |
| Gap | An element of any kind, known or open, has a derivation, an access or a meaning that the source does not show, and why. | missing, cause (open) | Where a trace stops. |
| Open element declaration | A thing of a kind that no known kind fits exists (section 4.7), with an optional home. | none | What exists that the model has no type for. |
| Open field value | The value of a field of a thing of any kind, by a field name that no statement holds. | none | A fact of a thing that the model has no field for. |
| Open relation | One thing relates to another thing or to itself by a kind that no statement fits, with an optional description. | none | How two things relate when the model has no relation for it. |
| Same as | Two elements are one element: the merged element and the kept element (section 4.9). | none | Which keys and names are one thing. |
| Part declaration | A part of a codebase exists, with its path prefixes (section 4.11). | none | Which files of a source do one thing. |

Transformation values: `identity`, `transformation` and `aggregation` supply the value. `join`, `group_by`, `filter`, `sort`, `window` and `conditional` only decide which rows or which value. Another transformation is not known to supply the value: the column `direct` of its row is 0.

### 4.1 Concept relation kinds
A concept relation reads as a sentence: subject, relation value, other. The value is the stored text. The list is open (section 4.6). The known kinds:

| Kind | Value | Meaning | Direction |
|---|---|---|---|
| related | `related_to` | The concepts are linked in another way. | none |
| synonym | `synonym` | The concepts have the same meaning under two names. | none |
| antonym | `antonym` | The concepts have opposite meanings. | none |
| preferred term | `preferred_term` | People should use the subject in place of the other. | The subject is the preferred term. |
| replacement | `replacement` | The subject replaces the other, which is no longer used. | The subject is the replacement. |
| translation | `translation` | The subject is the other in another language. | The subject is the translation. |
| parent concept | `narrower_than` | The subject is a kind of the other. | The other is the parent concept. |
| valid value | `valid_value` | The subject is one of the values that the other can take. | The subject is the valid value. |
| attribute | `attribute_of` | The subject is a property of the other. | The subject is the attribute. |
| same as | `same_as` | The subject is merged into the other: a merge (section 4.9). | The other is kept. |
| distinct | `distinct_from` | The subject and the other are not one concept. | none |

1. The values `related_to`, `narrower_than` and `attribute_of` are the values of the earlier kinds. A stored claim keeps its value and its meaning.
2. A concept relation `same_as` is a same-as statement from the subject to the other (section 4.9). A stored claim keeps its kind.
3. Another kind reads the same way: the subject relates to the other by the kind as written.
4. A concept relation `distinct_from` links its pair as any other relation does. The pair is no candidate of `atlas_concept_matches` while the relation is in force (section 14.1.1). The export writes it as a relation of another kind (section 15.1).

### 4.2 Glossaries, categories and terms
1. A concept is a term. A term belongs to one glossary.
2. The key of a concept does not name its glossary. A concept glossary statement gives the glossary. It is a single-valued field of the concept.
3. A concept without a concept glossary statement in force is in the default glossary of the project of its best declaration (section 15.4). A lookup that does not choose one declaration shows the default glossary of the project of each declaration in force.
4. Each project has one default glossary. Its key is the project id as a bare name: the runs of lowercase letters and digits of the id, joined by `-`. Its name is the project id. The table `default_glossary` holds the key of each project.
5. The default glossary is a fact of the project, not of a claim. It exists while its project exists, whatever the state of its declaration claim.
6. The script `locate` declares the default glossary when `atlas_locate` adds the project. The claim has a report as evidence, with origin `locate`. Its time is the time of the addition.
7. Migration 0012 writes the same claim for each project of an earlier store. Its time is the time of the latest claim of the project, else the time of the latest claim of the store, else the creation time of the revision. The migration reads no clock, so two migrations of one store give equal stores.
8. A user can declare more glossaries with a report. An extractor and a verifier can declare a glossary as a finding with a passage.
9. A category belongs to the glossary of its key. It has a name. It has one parent category at most, in the same glossary.
10. A term can be in any number of categories of its own glossary.
11. A term has a short description, a long description, an abbreviation and a usage. The long description is the definition of the concept declaration. A concept can be declared without a definition: a person who names a concept may give none. Its lookup and `atlas_tracked` then say that the definition is not known, and the term lacks its long description in the export.
12. A concept declaration keeps the name of the concept as written. Without a name of its own, it takes the name of the key as the input writes it, when that differs from the key form. A declaration whose key is already in its key form gives no name. The name is the `name` of the term in the export, and the name of the thing row. The short description is a description statement of the concept. The abbreviation and the usage are their own statements.
13. A glossary has a name and a short description. The name is in its declaration. The short description is a description statement of the glossary.
14. A category declaration mentions its glossary and its parent. Each must be declared first.

### 4.3 System kinds, owners, keys and classifications
1. The known system kinds. The list is open (section 4.6):
    1. `relational_database`: tables in databases and schemas.
    2. `file_store`: files or objects.
    3. `message_stream`: topics or queues.
    4. `interface`: an API that serves data.
    5. `application`: a program that keeps its own data.
2. A system has one kind. The kind is a single-valued field with the source order for structure (section 15.4).
3. An agent states a kind as a finding with a passage. A person and a script state it with a report or a passage.
4. The catalog import states a kind only from the system row of its rows file. An export query of a relational catalog writes `relational_database` there. A rows file can give another kind. No code guesses a kind.
5. An owner is text copied from the source: a person, a team or any name. It is a single-valued field of a system, a dataset or a codebase, with the source order for structure. An agent, a person and a script can state it.
6. The `owner` of a tracked thing (section 8.1) is a note of the tracking. It is not an owner statement. The export does not read it.
7. A primary key, a foreign key and an index each name fields in order. Each list holds at least one field. All fields of one list belong to one dataset. A list names each field once. The two lists of a foreign key have the same length.
8. The dataset of a key or an index is the dataset of its fields. The statement mentions its fields, and through them their datasets.
9. A dataset has one primary key. Its field list is a single-valued field of the dataset. Two primary keys of one dataset with other field lists are in conflict (section 15.4).
10. An index is known by its dataset and its name. Its fields and its uniqueness are single-valued fields of the index.
11. A foreign key is known by its dataset and both of its field lists. Its constraint name is a single-valued field of the foreign key. The constraint name copies the source, so the comparison key leaves it out (section 11.1).
12. A classification has a name and a description, both in its declaration. A name or a description statement cannot be about a classification.
13. A person declares a classification with a report. An extractor and a verifier declare one as a finding with a passage.
14. A classification assignment puts a declared classification on a concept or an asset: a system, a namespace, a dataset or a field. `propagate` says whether Atlas passes the classification to the entities that the lineage of the entity reaches. It is false unless the statement says true.
15. `propagate` is a single-valued field of the pair of classification and target, with the source order for meaning.
16. An agent can state a classification assignment as a finding with a passage. A person states one with a report.
17. A system kind statement can give the product: the database product or platform as the source gives it, such as PostgreSQL. The product is text copied from the source, so the comparison key leaves it out (section 11.1).
18. The product is single-valued together with the kind. A kind statement without a product leaves the product to the next claim in agreement (section 15.4).

### 4.4 Foreign keys and joins
1. A foreign key is a constraint that a source states. A relationship statement, a join, says that records of two datasets match on paired fields.
2. A foreign key is evidence for a join from its dataset to the dataset that it refers to, with the cardinality `many_to_one`.
3. The atlas never creates a relationship claim from a foreign key. An agent or a person states the join as its own statement, with its own evidence.
4. The catalog import writes a foreign key statement for each foreign key row. Imports before migration 0013 wrote a relationship with the cardinality `many_to_one` instead. Those claims stay. A reading keeps each one while its quote occurs in the rows file (section 7).
5. Every lookup that answers how two datasets join lists each foreign key in force as a `many_to_one` join from its fields to the fields that it refers to. The claim of the line is marked as a foreign key, with its constraint name, its claim id, its state and its citation.
6. A join statement and a foreign key that pair the same fields give one join line, which cites both claims. The line shows the join of the first claim.
7. `atlas_about` on a dataset also shows each foreign key as a key fact, apart from the join lines.

### 4.5 Persons
1. A person is a declared thing with the key `person:<person name>` and a name. The store holds the names of speakers as the sources give them. Section 8.4 gives the form of a person name.
2. A person has an optional role, as text that the user or the source gives, and an authority from a closed list: `authoritative`, `informed`, `unknown`.
3. Without an authority statement a person has the authority `unknown`.
4. The role and the authority are single-valued statements. Section 8.4 says which claim gives each.
5. Only the user states an authority. The boundary refuses an authority statement that a person did not state (section 15.4).
6. The user and an agent with evidence state a role. The registration of a transcript records the role that the user gives for a label as a statement of the user (section 8.4).
7. The user declares a person through `atlas_declare`. An extractor and a verifier declare a person as a finding with a passage. They never state an authority. The registration of a transcript declares, by a script, the person of each label that the user gives and that no claim declares, with the label as its name. A submission of findings declares the person of a speaker label that names no declared person (section 8.4).

### 4.6 Open and closed lists
1. A list of names that describes the world of the organization is open. The open lists: the kind of a system (section 4.3), the kind of a concept relation (section 4.1), the transformation of a derivation (section 4), the cause of a gap, and the kind of a source (section 8.2).
2. An open list has known names. A known name has its own behaviour in the lookup, the source orders and the export.
3. Any other name is valid in an open list. The atlas puts it in one form and gives it the generic behaviour of its list.
4. The level of a namespace is free text that copies the source. It is open already.
5. A list of names that describes the procedure of the skill is closed: the state, the method of a verdict, the reason of a rejection, the form of evidence, the authority of a person, the reason of a statement not exported, and the reasons of the coverage of a part. These lists are closed too: the access mode, the cardinality of a join, the match of a meaning, the status of a rule scope and the missing statement of a gap.
6. A closed list accepts only its members.
7. A name of an open list in an input is any text of at most 120 characters that holds a character that is not blank. Other input is refused with one problem.
8. A boundary puts a name of an open list in one form:
    1. The name is put in Unicode normal form NFC and case folded.
    2. Each run of blanks, `-` and `_` becomes one `_`.
    3. No `_` stays at the start or the end.
    4. Letters and digits of any script stay.
9. "Data Lake", "data-lake" and "DATA_LAKE" all give `data_lake`. A name in another script, such as "データレイク", stays as it is.
10. When the form of a name equals the form of a known name, the name is that known name. "Relational Database" gives the known `relational_database`. So a store never holds a known name and a spelling of it as two values.
11. Any other name is another name in its form.
12. The tool schema of an open list is text of at most 120 characters. Its description lists the known names with their meaning, says that another name in plain words is valid when none fits, and says that a known name that does not fit is never chosen.
13. The store keeps each name in the form that it was written in. No database constraint limits a column to the known names, so the open lists need no migration.
14. A name that the store holds is read as written, of any length and any characters. It is the known name that it spells, else another name. This read never puts it in a form, never raises, and never turns the claim into an unrecognized claim. A claim that an older or newer version stored in another spelling keeps that spelling.
15. The generic behaviour of another name:
    1. Another transformation is not known to supply the value. The trace and the rule propagation follow it as any derivation.
    2. Another source kind comes after each kind that the source orders name, equal with every other kind that they do not name (section 15.4).
    3. The lookup shows another name as stored.
    4. The export writes another name in a generic form that carries it as stored (section 15.1). The export never fails for another name and never leaves its claim out.
16. The extractor, the verifier and the atlas skill use a known name when one fits and write another name in plain words when none fits. They never choose a known name that says something else.

### 4.7 Open forms
1. An open form holds a fact that no known statement fits. The open forms are the open element, the open field value and the open relation.
2. An open element is a thing of a kind that no known kind fits. It has a kind name and a name. The statement `open_element` declares it.
3. The key of an open element is its kind name, a colon and its name. One key form serves every kind name.
4. The key holds the name in its one form. The declaration keeps the name as the source writes it. Without a name of its own, the declaration takes the name of the key as the input writes it.
5. An open field value gives the value of one field of one thing. The thing is of any kind: a known thing, a classification or an open element. The field has a field name.
6. An open field value is single-valued for each thing and field name. The single-value choice selects the value, with the source order for meaning (section 15.4).
7. An open relation relates a subject to another thing by a kind name. Each of the two things is of any kind. The subject and the other thing can be one thing.
8. An open relation can give a description. The description copies the source. The description is single-valued for each subject, kind name and other thing, with the source order for meaning.
9. A boundary puts a kind name, a field name and the name in a key in the form of section 4.6, item 8.
10. Only a name that holds no character that is not blank is refused. A name has no length bound.
11. A kind name whose form is a known kind is refused. The problem names the known kind and its key form.
12. A kind name that is close to a known kind, as a misspelling is, is not refused and the key is not changed. The result of the write adds a note that names the known kind and its key form. A problem that an element of that kind is not declared names the known kind too.
13. A stored open name is read as written, as the names of section 4.6, item 14 are.
14. A name, a description, an owner, a classification assignment and a gap can be about an open element. The subject of a gap is an element of any kind.
15. Each open statement is a claim. It has evidence, a state, verdicts and support as any other claim.
16. A person states open forms through `atlas_declare`. An agent or a script states them as any other statement. The extractor and the verifier state them as findings through `atlas_submit_findings`.
17. A submission or a declaration records each statement that parses and names only declared things. It refuses a statement that names a thing that is not declared, and each statement that names a thing that only a refused statement declares. Each refused statement is listed with its position and its reason. A refused open form does not stop the other statements.
18. One implementation serves every kind name, relation kind and field name. A new name needs no code change, no migration and no schema change.
19. The kind of the thing row and of the declaring claims of an open element is `open_element` for every kind name. One function gives the declaring kind of a reference. So a thing row that leaves with one declaration is built again from another declaration in force.
20. When to use an open form:
    1. Use a known statement when one fits.
    2. When none fits, use an open form. Write each kind name and field name as a short name in lowercase words.
    3. Before writing a new name, reuse a kind name, relation kind or field name that the store holds. The claim-task result and the gap report list them.
    4. Never drop a fact for lack of a type.
21. `atlas_about` on a thing shows its open field values and each open relation at either end, each with its support. The values of one open field are in the order of the single-value choice, the selected value first. The declaration of an open element shows its name as written.
22. The search entry of an open element has its kind name as its kind and its name as written as a name (section 14.2).
23. The export writes each open form as an entity of a generic type that carries its names (section 15.1).
24. An open element can name a home: a system, a namespace, a dataset, a process or another open element. The home is a reference with the key rules of every other reference. A key of a kind that a home cannot take is refused in words that name the key forms of each kind of home. A declaration that names a home mentions it, so the home must be declared.
25. A missing home is legal. The key of an open element does not hold its home.
26. The home is a single-valued field of the open element, with the source order for meaning, apart from its name. The home of an open element is the home that the single-value choice selects among its declarations that are not rejected and name a home. The lookup, the thing row and the export give that home. When the selection changes, the container of the thing row follows. An open element with no such declaration has no container.
27. A routine parameter is an open element whose home is the routine, a process. A formula accepts an open element as an input, such as such a parameter.
28. The lookup shows the home of an open element on its own line, after the line of its name.
29. An open element home follows each rule of a home of another kind: the key rules, the worded problem for a key of a wrong kind, the home by precedence in the thing row, the lookup and the export. The lookup of an open element lists the open elements that it holds as the things that it contains.
30. A chain of homes has no limit of depth. An open element can hold an open element that holds another, at any depth.
31. An element is never its own home. A declaration whose home is its own element is refused. The problem names the key and says that an element is never its own home.
32. A chain of homes can return to its start through other elements. The declarations of such a chain can arrive in separate submissions. The boundary then cannot see the chain. The store keeps the claims. The boundary refuses none of them. A chain that returns within one submission or one declaration call is kept too. One rule serves both cases. The thing rows then hold a chain of containers that returns to its start. Each walk of containers ends at the first thing that it met before. This holds for the index, each lookup, the search within a thing, the rules of a thing and the export.
33. An open element home that no claim declares is refused, as a home of another kind is. The declaration mentions the home. So the home must be declared. The atlas states no path container for it (section 19.5). The home of an open element is not on the key path of the element. So no key path asks for it. The key of the home gives its kind and its name. No fact says that the home exists apart from the claim that names it. A reader declares an open element home in the same submission or before. The problem prints the key of the home as written, without escapes. It says that the home is not declared. It names the key form of each kind of home, as the problem for a key of a wrong kind does. So a key such as `table:shop/crm/customer` leads the reader to the dataset key.
34. A lookup by system finds an open element through its chain of homes. A search within a thing finds each open element that the thing holds, at any depth. The rules of an open element include the rules of each thing on its chain of homes.

### 4.8 Nullability and default value of a field
1. A field declaration can give `nullable`: false when the source states that the field is NOT NULL, true when it states that the field is NULL.
2. A field declaration can give `default_value`: the default of the field, copied from the source.
3. Both take the form of the data type. Each is optional, each copies the source, and the comparison key ignores each (section 11.1). Together with the data type they are one single-valued field of the field declaration, with the source order for structure (section 15.4).
4. A NOT NULL constraint is the nullability of its field. It is not a rule and not a rule scope. A default is the default value of its field. It is not an open field value.
5. The lookup shows them after the data type: `null` or `not null`, then `default` and the value.
6. The export writes them as `isNullable` and `default_value` of an `rdbms_column`, and as `is_nullable` and `default_value` of a `dataatlas_field`.
7. A catalog rows file gives them in a field row (section 11.2.1). The catalog import has version 3 since the rows file can give them.

### 4.9 Merges
1. A same-as statement merges two elements into one. It goes from the merged element to the kept element. No record is edited: the lookups and the export resolve each key through the merges when they read the store.
2. One rule of kinds decides which elements can be one element. Two elements of two known kinds can never be one. An open element whose kind name is a known word (section 19.7, item 8) can be one with an element of the kind that the word stands for, and with an open element. An open element of another kind name can be one with an element of any kind: a person can say that a `table_type` is a dataset.
3. A same-as statement whose two elements break the rule of kinds, or that names one element twice, does not parse. The groups of merges follow the same rule, from the same function.
4. Each kind of element with a key merges by the same rule: a concept, a person, a system, a dataset, a field and each other kind. A classification is the exception: no merge joins a classification, because the export gives a classification no entity of its own to merge.
5. Only a same-as statement in force can join. A same-as statement that is rejected or stale joins nothing.
6. The same-as statements in force join their elements into groups, in the usual order of statements: the single-value choice with the source order for meaning (section 15.4).
7. A statement joins nothing when it names an element that no declaration in force holds. It joins nothing when it names a classification. It joins nothing when the elements of the two groups that it would join break the rule of kinds. It joins nothing when a rejected merge names one element of each of the two groups.
8. A rejected merge is a same-as statement whose state is rejected, by a person or by a verifier. It names a pair of elements, in either direction. The pair stays in two groups, also through a third element.
9. A merge that a person states on the same pair after the rejection joins the pair: the latest statement of a person wins. The time of the rejection is the time of its latest rejecting verdict.
10. Each group has one kept element. Every other element of the group is merged into it. So a chain of merges leads to one kept element.
11. The kept element of a group is chosen in this order. The rule is exact: one store gives one result.
    1. The direction of a merge that a person stated: its merged element is never the kept element, and its kept element comes first.
    2. A known element before an open element.
    3. The element with the earliest declaration in force.
    4. The smallest key.
12. No count of statements takes part in the choice. A later claim about an element does not move the kept element to another key.
13. The direction of a same-as statement that no person stated does not decide the kept element.
14. Two same-as statements of a person can close a cycle. The cycle does not fail. The later statement of the two, by its recorded time, decides the direction. Its elements stay in one group.
15. The merged element keeps its key in the store. Each element keeps its key after a second run, a change of name and a merge.
16. Each statement that mentions a merged element counts for the kept element. A lookup by the key of a merged element answers for the kept element. Its first line says that the key is merged and names the kept element.
17. A lookup by the key of a kept element names the elements merged into it on its first line.
18. One function shows a merge with its support: after the first line, each same-as claim that joins the group, with its support. `atlas_about`, `atlas_concept`, `atlas_rules`, `atlas_upstream` and `atlas_downstream` show it for a key of a group. `atlas_find` shows it below the line of a merged key that matched.
    1. `atlas_about` and `atlas_concept` list the claims about each element of the group. They render each element that a statement names by the key of its kept element. A declaration keeps the key that it declares, and a same-as statement keeps both of its ends: each says which key it is about. So equal facts of the group give one line, with each claim that states them.
    2. Each list names the kept element once: the contents of a system, a namespace or a dataset, and `stored in` of a concept.
    3. `atlas_rules` lists the rules of each element of the group, and a rule that one element requires is required. `atlas_upstream` and `atlas_downstream` walk from each element of the group, and go on from each element of the group of a thing that they reach. `atlas_find` shows a merged element as its kept element, once, and names the key that matched.
19. A merge of a container does not merge the things inside it. A field of a merged dataset keeps its key and its dataset. A merge of two such fields is a same-as statement of its own.
20. One pure function computes the groups, their members, the kept element of each and the statements that join nothing, with why. The lookups and the export use it. The export reads the same facts from the claims (section 15.1, item 6).
21. The gap report names each cycle of the same-as statements that joined (section 15.7).
22. `atlas_infer` states the merges that exact rules show (section 19.7).

### 4.10 Decisions of the user on names and concepts

| The user decides | The statement or verdict that records it |
|---|---|
| Give or change the name of a concept | A concept declaration of the same key with the new `name`, reported by the user. A later name of the user replaces an earlier one (section 15.4). The key does not change. The earlier written names stay names of the concept. |
| Select the name of a merged concept | A concept declaration of the kept key with the selected `name`, reported by the user. |
| Merge two concepts | A `same_as` statement reported by the user. The direction that the user states decides the kept element. |
| Undo a merge | A verdict of the user that rejects the same-as claim. The pair stays apart (section 4.9). |
| Divide a concept | A declaration of each part as a concept, and a relation `narrower_than` from each part to the divided concept, reported by the user. The divided concept stays. `atlas_concept_links` and `atlas_relink` read the documents again for each part. |
| Prefer one of two concepts that stay apart | A relation `preferred_term`. |
| Confirm or reject a statement | A verdict with `atlas_record_verdicts`. |

1. A run never overwrites one of these decisions. A source that states another value gives a conflict, and `atlas_report` lists it under the conflicts that a person decided.

### 4.11 Parts of a codebase
1. A part is a group of files of one codebase with one role in the source. Its container is the codebase. Its name is unique in the codebase.
2. A part declaration holds the part and one or more path prefixes. A path prefix is a folder path or a file path relative to the root of the codebase. The empty prefix means the whole codebase.
3. A boundary drops the blanks and the `/` at the ends of a prefix, and each empty name and each name `.` inside it. It refuses a prefix with the name `..`. It refuses a part declaration that gives one prefix twice.
4. A prefix holds a path when the prefix is empty, when it is the path, or when the path starts with the prefix and `/`.
5. A file belongs to the part with the longest prefix that holds its path. A file that no prefix holds belongs to no part.
6. The prefixes of a part are the prefixes of the part declaration that the single-value choice selects (section 15.4).
7. A part takes a description statement. It says what the part does and its role in the source. A part that other parts call for shared logic says so.
8. The description of a codebase says what the source is for, and how it relates to the sources that the atlas holds.
9. `atlas_declare` refuses a part declaration that gives a prefix that another part of the same codebase holds. A part holds the prefixes of its selected declaration, and the prefixes of a declaration earlier in the same call. A new declaration of a part replaces the prefixes that the part held, so a call that moves a prefix declares the part that gives it up first.
10. Only `atlas_declare` declares a part. The extraction boundary accepts no part declaration.
11. A part declaration and the description of a part or a codebase follow the rules of every statement: producer, origin, evidence and the single-value choice. A statement of a person wins. A statement of a person cites no file, so it holds over builds.
12. A part is not exported (section 15.5). The description of a codebase is exported.
13. The picture of a codebase is its selected description and its parts with their prefixes and selected descriptions. The plan (section 10, item 4) and each file task (section 10, item 9) use it.

## 5. Claims, evidence and producers
1. A claim is one statement, its evidence, its producer and the time it was recorded.
2. The id of a claim is `c-` and 16 hexadecimal digits of a hash of the statement and the evidence. Fields at their default are not hashed. The producer and the time are not hashed.
3. Evidence has three forms:
    1. A passage: a document, a revision, a first and last line, and a quote. A verifier can open it again.
    2. A report: who reported it and what they reported. A verifier cannot open it again.
    3. An inference: the ids of the claims that the statement rests on, a method and a reason (section 19). A reader checks it by the claims that it rests on.
4. A producer is one of three kinds:
    1. A script, with its name.
    2. An agent, with its name and its model.
    3. A person, with their name.

### 5.1 Claims that this version does not recognize
1. A store can hold a claim that this version does not parse, such as one that a newer version wrote: a statement kind, a reference kind or a name of a closed list that this version does not know, or a record in another form.
2. A claim whose state is not a state that this version knows is an unrecognized claim too.
3. Each read of a claim row parses it into a claim with its state, or into an unrecognized claim. An unrecognized claim holds the id, the kind, the stored record and the stored state of its row as written. Reading it never raises.
4. The state of an unrecognized claim follows its verdicts and the readings of its document, as the state of each other claim. A claim whose state this version does not know keeps that state.
5. This version never deletes and never writes a row of the statement tables for an unrecognized claim. A row that a newer version wrote for it stays, the `thing` row too. So a thing that a claim in force declares keeps its row.
6. The reading of a changed document parses the evidence of each unrecognized claim that cites it on its own. When the statement, the evidence and the time parse, the claim follows the keep rule by its quote, as each other claim. Its statement is compared by its kind and its stored statement. When they do not parse, a claim in force is kept and a stale claim stays stale.
7. A claim accepted for a waiting task that this version does not parse stays in the task as stored. It takes no part in the comparison of a review.
8. A typed read leaves it out: a trace, the rules, the joins, the search index, the review plan and the statements of a unit.
9. What this version cannot do with a claim that it does not understand:
    1. It can add a statement that an unrecognized claim already holds again, under another id.
    2. The review plan leaves unrecognized claims out.
    3. The search adds no text for them.
10. `atlas_about` lists each unrecognized claim that mentions the thing, after the other lines, with its kind, its id, its stored state and its stored record. A thing with only unrecognized claims is not unknown.
11. The export lists each unrecognized claim as not exported, with the reason `unrecognized`, its kind and its stored record (section 15.5).
12. The gap report lists each unrecognized claim with its id, its kind and its stored record (section 15.7).
13. A stored verdict that this version does not parse, such as one with a method or a reason that a newer version wrote, is an unrecognized verdict. It is kept with the claim of its row and its stored record. The support of the claim shows it as stored. It takes no part in the choice of a value. A verdict whose outcome this version does not know takes no part in the state of its claim.
14. A thing row of a kind or a key that this version does not know gets no entry in the search index, and adds no container to a trace.

## 6. Verdicts and states
1. A verdict is a separate record on one claim. It has a producer and a time.
2. `Upheld` gives a method: `reproduced`, `stated` or `implied`. Only the review script writes `reproduced`.
3. `Rejected` gives a reason: `not_stated`, `wrong_thing` or `wrong_detail`. It can name a replacement claim.
4. The verdicts that count: if a person gave a verdict, only the latest verdict of a person counts. Otherwise all verdicts count.
5. The index computes the state of each claim. It applies the rules in this order:

| Order | State | Rule |
|---|---|---|
| 1 | rejected | Every verdict that counts rejects the claim. |
| 2 | stale | The claim cites a document. The latest reading of that document has another revision than the claim cites, and that reading does not keep the claim (section 7). Or the claim is inferred, and a claim that it rests on is not in force, or an inference run withdrew it (section 19.2). |
| 3 | unverified | The claim has no verdict. |
| 4 | upheld | Every verdict that counts upholds the claim. |
| 5 | contested | Some verdicts uphold and some reject the claim. |

6. "Latest" orders by the recorded time, then by load order.
7. A rejected claim stays rejected. It never becomes stale.
8. A claim with a report as evidence is never stale. An inferred claim is stale only by section 19.2.
9. A lookup result names the person when a person's verdict decided the state. It names the producer of an unverified claim.
10. The statement tables of the index hold only claims that are unverified, upheld or contested. A rejected or stale claim stays in the claim table with its state.
11. A thing is declared while at least one of its declarations is neither rejected nor stale.

## 7. Readings and the stale rule
1. A reading says: the atlas saw this document at this revision at this time. It has no line range.
2. A reading also lists the claims that it keeps (`kept`), and the version of each reader of the revision (section 7.2).
3. The revision of a document is the first 16 hexadecimal digits of a SHA-256 hash of its text.
4. A script writes readings when it plans or imports a document. The producer is a script. A worker's submission writes no reading.
5. A script writes a reading only if the latest reading of the document has another revision.
6. Before it writes a reading, the script checks each claim of the document that cites another revision and is not rejected, a stale claim included. If the claim's quote occurs in the new text, the reading keeps the claim. The check counts each run of whitespace, line breaks included, as one space.
7. A stale claim whose quote comes back in a later revision is kept by that revision's reading. A claim comes back when its quote comes back.
8. A rejected claim is never kept.
9. One statement is in force once. The reading does not keep a claim if a claim that cites the new revision, and is not rejected, has the same comparison key (section 11.1). Of several claims with one comparison key, the reading keeps only the first: a claim in force before a stale claim, then the earliest.
10. A kept claim keeps its id, its verdicts and its state. Its citation still names the revision and the lines where it was read.
11. A document that a plan covered before and that is gone now gets a reading at the revision of the empty text. The empty text keeps no claim, so all its claims that are not rejected go stale.
12. When a reading is loaded, the index computes the state of each claim of that document again. A claim goes stale when the new revision is seen, not when a worker finishes.
13. When the script writes a reading, the unfinished tasks of other revisions of the document end as superseded (section 10.1).
14. The same rule covers source files, definition files, dataset renderings, catalog rows files, the files of document sources and transcripts. A meaning claim on a field line that did not change survives a new rendering.
15. A script also writes a reading of a document whose latest reading names an older version of one of its readers. The new reading has the same revision. It keeps no claim: the claims of the document cite that revision and stay in force.

### 7.1 A statement that the atlas already holds
1. A claim holds its statement while it is unverified, upheld or contested.
2. A new statement that a claim of the same document already holds creates no second claim. This applies to an extraction, a review and a catalog import.
3. A new statement creates no claim either if a rejected claim of the same document has the same comparison key and its quote occurs in the text that the new claim cites: the text of the unit, or the rows file of a catalog import. A rejection stands while the text that it judged stands.
4. Two statements are the same statement when their comparison keys are equal (section 11.1).
5. A stale claim holds no statement, and neither does a rejected claim whose quote is gone. A new revision can therefore state it again as a new claim.

### 7.2 Reader versions
1. A reader turns the text of a source into claims or into stored text. The readers: the catalog import script (`catalog-import`) and the prompt of the extractor agent (`atlas-extractor`). The reasoner reads no document, so it is no reader (section 19.4).
2. Each reader has a version, a whole number from 1. The column `readers` of a reading holds the version of each reader of the revision, as a JSON object by reader name.
3. A catalog rows file has the reader `catalog-import`. Every other document, a transcript included, a dataset rendering included, has `atlas-extractor`.
4. A document is due when its latest reading names an older version of one of its readers than the current one, or lacks one of them.
5. `atlas_read_tracked` reads the due documents of each item again, after it reads the item. A due rows file is imported again from its stored text. Any other due document gets a new reading at its revision, with the current readers of its kind at their current versions, and every task of that revision ends as superseded, done and failed tasks included. The map then lists it, and a plan names its units again.
6. A reading can name a reader that this version does not know, such as the transcript parser of an earlier version. The store still opens. Such a name counts for nothing: a document is due by the readers of this version only.
7. A second build on unchanged sources, with no new reader version, writes no reading, adds no claim and removes none.
8. The current versions are the defaults of `ReaderVersions` in `atlas/readers.py`. The service takes them through its constructor.
9. The file `tests/reader_versions.json` keeps, for each reader, the SHA-256 digest of its files at each version. The files of a reader are each file that changes its output: `atlas/catalog.py` and `atlas/units.py` for the catalog import, `catalog/agents/atlas-extractor.md.j2` and `atlas/units.py` for the extractor. The file also keeps the versions of the prompt of the reasoner, `catalog/agents/atlas-reasoner.md.j2` alone. The digest is of the name and the bytes of each file, in that order. A test fails when the files of a reader do not have the digest of its current version, or when two versions share a digest. A change to a reader therefore comes with a new version and a new digest line in the same diff.

## 8. Projects and documents
One database holds the atlas of every project. Systems and datasets are shared by projects.

1. The project is the git repository that holds the agent's working directory, or that directory when no repository holds it. Clones of one remote are one project.
2. The project id is `<project folder>-<hash>`. The hash is of the normalized `origin` URL, or of the path without a remote. Normalized: lower-case host and path, no scheme, user, port or `.git`.
3. `atlas_locate` adds the project to the `project` table and returns its id. Each build tool takes it as `project`. A new project gets its default glossary in the same transaction (section 4.2).
4. Each claim and each reading names its project. A codebase belongs to the project that declared it. Another project cannot declare it or add its sources.
5. The `document` table holds the text of each document revision that a reading saw: source files, the rows of a catalog import, the definitions of views and routines, dataset renderings, the files of document sources and transcripts. A gone document has an empty text. Each revision has the kind of its source (section 8.2).
6. A rows file is a staging file. `atlas_import_catalog` deletes it after the import commits.
7. One line splitter is used everywhere. It splits only at line feeds and removes the carriage return of a CRLF ending.

### 8.1 Tracked things
1. The owner tracks repositories and sources. Tracking writes a declaration and a row of the `tracked` table in one transaction. It reads no file and starts no build.
2. A row has the project, the key (`codebase:<name>`, `system:<name>`, `documents:<name>` or `transcript:<name>`), the kind of the source (section 8.2), the root directory of a codebase, the path of a document source, the optional rows file of a system, the patterns of a codebase as JSON, the optional owner, the time added and the time untracked (null while tracked).
3. `atlas_track_repo` takes an absolute directory path, an optional name and optional patterns. The key is `codebase:` and the key form of the name, or of the directory name, as written (section 3, item 9). The declaration keeps the written name. A path that is not a directory is refused.
4. The declaration is a claim with a report as evidence, through the code path of `atlas_declare`. The producer is the script `track`, and the report's origin is the text `user`. The tools take no person name.
5. There are no default patterns: no list of folder names fits every repo. The agent chooses the patterns of each repo from its layout and stores them with a second `atlas_track_repo` call. A repo without patterns stores null: `atlas_track_repo` returns its layout, `atlas_tracked` shows that no file patterns are set, and `atlas_estimate` and `atlas_read_tracked` name it and read nothing of it. An empty list clears the patterns.
6. Files in an excluded directory are never counted or read for a tracked repo. One function lists the names: tests, fixtures, vendored and generated code, `node_modules`, virtual environments, build output. Each directory whose name starts with `.` is excluded too.
7. Tracking a tracked repo again updates its root, and its patterns when given. Without patterns it keeps the earlier ones. Tracking an untracked thing again tracks it again.
8. `atlas_track_source` takes a name, and an optional rows file path. The key is `system:` and the key form of the name as written (section 3, item 9), or the declared key that section 3, item 17 gives, and the declaration keeps the written name. The same holds for the system that it is part of. Tracking it again without a path keeps the earlier path. `scopes` records the parts of the source in use: each scope is the names that start its dataset paths, outermost first, at any depth. The description of `scopes` gives its form: a list of parts, each part a list of names, outermost first, with an example for a schema and one for a database with a schema. A value of another form is refused with a message that gives the form and the examples. A scope is a prefix of a dataset path and not a thing of its own; a later kind for a database or a schema can take these prefixes as its keys. `atlas_map_connections` records which system, and which scope of it, each connection identifier in code reaches. Two repos of one project can use one identifier for different systems, so a connection is mapped for every repo of the project (table `connection`) or, with `repo`, for one repo (table `codebase_connection`). In the files of that repo, the repo's own connection replaces the connection of the same identifier that holds for every repo. Every extract and review task lists the connections that hold for the repo of its document. A change reopens only the units of the repos in which the identifier now reaches something else. A connection without an identifier, mapped with `repo`, is the system of that repo: the system that a unit of the repo runs its statements on when it names no connection, as a SQL file of a database project does. It is stored with the empty identifier, only for one repo, and every task of the repo shows it. A finding that names no connection, and whose claim is about that system or a thing in it, took the system of the repo, as a finding that names an identifier took that identifier's reach; the claim leaves force while the map says otherwise. A change of it reopens only the extracted units of the repo that hold a claim that rests on it, or a gap with cause `unknown_connection` that names no connection, and the result counts only those. Only an entry without `identifier` states it: an identifier that holds only blanks is refused. `forget_repo_system` forgets it. A statement on a connection that neither the map nor the unit resolves gets a gap with cause `unknown_connection` and no dataset: the atlas does not guess a system.
9. `owner` is optional free text on both tracking tools: who is responsible for the repo or source, a person, a team or any string. It is stripped, and empty means none. The agent never asks for it and passes it only when the user says it. Tracking again without `owner` keeps the earlier owner; with `owner` it replaces it. `atlas_tracked` shows it on the item's line when one is set.
10. A concept needs no row: one `atlas_declare` call with one concept declaration records it with the person's words. The key can hold the name as the person says it (section 3, item 9), and the definition can be left out.
11. `atlas_tracked` reads the database only. The state of a thing: `building` when a task on its documents is open; else `waiting` when the atlas holds a document of it with lines that wait for a plan, as `atlas_map` lists them; else `no rows file: the sources that name it state its facts` for a system without a rows file; else `built` when the atlas holds a document of it; else `tracked`. A system without a rows file holds no document of its own to read. It never shows `built`, before or after a read. A transcript, which registration stores at once, is `waiting` until it is planned, and `built` only after its extract tasks end. The documents of a codebase are below its key. The documents of a system are below its key, `catalog/<system>` and `dataset:<system>`.
12. `atlas_untrack` sets the time untracked. Claims, documents and tasks stay.
13. `atlas_repo_files` reads no file content. It lists the most common file suffixes of a tracked repo outside excluded directories, at most `suffixes` (default 30), each with its file count and the five folders that hold most of them, and the repo's patterns if set. A folder is the first two parts of a file's directory below the root, `.` for the root. A file without a suffix counts under its name.
14. `atlas_estimate` uses no model and writes nothing. For each tracked repo it lists the matching files outside excluded directories and compares each revision with the latest reading. It counts new, changed and unchanged files. Each count takes the singular form of its noun for one and the plural form for any other count. A document source counts the files that `atlas_read_tracked` reads of it in the same way, and a document source whose path is gone gets one line that says so. A transcript, which registration stores, counts its stored documents with lines that wait for a plan: a build reads no file of it. The total adds the new and changed files and those transcript documents. A tracked system is left out: its rows file is imported whole, with no model. No tokens and no price: before a build the agent says which files it will scan and which concepts it will link them to.
15. `atlas_read_tracked` is the first step of a build. For each tracked repo with patterns it runs `atlas_add_sources` with the stored root and patterns, without excluded directories. For each tracked system with a rows file it runs `atlas_import_catalog`, which deletes the file. A missing rows file is one line of the result, not a failure of the tool. It also reads each tracked document source, records the coverage of each source (section 8.5) and reads again each due document (section 7.2).
16. `atlas_concept_candidates` writes nothing. It lists glossary-like files (a file name with glossary, dictionary, definitions or terms) of the tracked repos outside excluded directories and of the documents the atlas holds, and the most common words of declared field names, at most `listed_words`.
17. `atlas_track_documents` and `atlas_track_transcript` track sources that are not things: they write no declaration (sections 8.3 and 8.4).

### 8.2 Source kinds
1. Each tracked source and each document revision has a kind. The kind is a name of an open list (section 4.6). A new kind needs no change to the stored model.
2. The known kinds: `catalog`, `code`, `document`, `transcript` and `rendering`.
3. A tracked repo has the kind `code`, a tracked system `catalog`, a document source the kind it was tracked with, a transcript `transcript`.
4. The kind of a document revision is set once, when a script stores it, and never derived later:
    1. A rows file, and the definition of a view or a routine that a catalog import keeps: `catalog`.
    2. A file of a repo whose suffix is `.md`, `.markdown`, `.txt`, `.rst` or `.adoc`, in any letter case: `document`. Any other file of a repo: `code`.
    3. A file of a document source: the kind of the source.
    4. A transcript: `transcript`.
    5. A dataset rendering: `rendering`.
5. A kind that the code does not know is stored and exported as given. The source orders do not name it, so it comes after each kind that they name, equal with a rendering and with every other kind that they do not name (section 15.4).
6. Migration 0014 gave each earlier document revision the kind that the export derived from it before, by the rule that item 4 and its first, second and fifth points give, with the addition that any document that a script read is `catalog`. No export changed.

### 8.3 Document sources
1. `atlas_track_documents` takes an absolute path of a file or a folder of written text, an optional name, an optional kind and an optional owner. It reads no file.
2. The key is `documents:` and the name, or the file or folder name made into a bare name.
3. The kind is a known source kind or another name, put in the form of section 4.6, `document` when left out. The kinds `catalog`, `transcript` and `rendering` are refused: those sources have readers of their own.
4. A path that does not exist is refused. A path inside the root of a tracked repo of the project is refused: its files are read as files of the repo, and a written-text file of a repo keeps the kind `document`.
5. `atlas_read_tracked` reads a document source: a file, or each file below the folder outside excluded, dot and ignored folders. Each text file becomes a document named by the key, `/` and its path relative to the folder, or the file name. The thing it is about is the key. Its reader is `agent`, so it gets extract tasks by the same path as a file of a repo, with line numbers as locations.
6. A file that is gone from the source gets a reading of the empty text, as a file of a repo does.

### 8.4 Transcripts
1. A transcript is a UTF-8 text file. Its locations are line numbers.
2. `atlas_track_transcript` takes an absolute file path, an optional name and, for each speaker label that the user speaks of, an optional person key, role and authority. The key is `transcript:` and the name, or the file name without its suffix made into a bare name. The document is the key, `/` and the file name. The tracked row keeps the path.
3. The tool reads the file and stores it at once, unlike the other tracking tools. Registering the transcript again reads the file again.
4. The store keeps the text as written. The tool puts it in Unicode normalization form C, splits lines at line feeds, removes the carriage return of a CRLF ending and ends each line with a line feed. The revision is computed on that text.
5. The tool parses nothing. No grammar of labels finds the speakers of a transcript. The reader of a transcript names the speaker of each passage that it cites.
6. A label is the name of a speaker as the transcript writes it.
7. A person name holds the words of a name in Unicode normalization form C and without letter case, of any script, with `-` between them. Inside a word, `%` is written `%25`, `/` is written `%2F` and `-` is written `%2D`. A bare name that holds only letters, digits and `-` is a person name.
8. Two labels that differ only in letter case, in blanks or in Unicode composition have one person name.
9. The person of a label that the user gives is the person key that the user gives for it, else `person:` and the person name of the label.
10. The script declares the person of a given label when no claim declares it, with the label as its name.
11. When the given person key differs from the key that the label alone gives, the registration states the label as a name of the person. A later label of a finding then finds the person by that name.
12. The name statement, the role and the authority of a given label are statements of the user.
13. A person rejected the declaration of a person when its declaration claim has a verdict of rejection. A given label may name such a person. The registration then records no name, no role and no authority for the label.
14. A registration writes the tracked row, the reading, the person claims and the coverage in one transaction. A label without a declared person stops none of these writes.
15. The tool result names the transcript, its document and its revision. It lists each given label with its person. It lists each given label without a declared person, with its person key and the reason. It lists each statement of the user that the store refused, with the problem.
16. A finding has an optional field `speaker`: the label of the person who says the quoted lines, as the transcript writes it. It is a field of the finding, not of its passage. The claim id does not depend on it.
17. The extraction boundary refuses a finding with a speaker whose evidence is not a passage of a transcript.
18. The extraction boundary refuses a finding with a speaker whose label is in no line of the stored text of the cited revision at or before the last cited line. The comparison takes each run of blanks as one space and ignores letter case. The problem names the label and the line.
19. The person of a speaker label is the first of these persons. First, the declared person in force whose key holds the person name of the label. Second, the declared person in force with a name in force whose person name is the person name of the label. Among several such persons, it is the person with the smallest key. Third, the person `person:` and the person name of the label, which the submission declares.
20. A name in force of a person is the name of a declaration in force of the person or the name of a name statement in force of the person.
21. A person that a submission declares for a label has the label as its name. Its producer is the agent of the submission. Its evidence is the passage of the finding. A submission declares one person once, with the passage of the first finding that names it.
22. A person whose declaration a person rejected stays undeclared. The finding is then kept without a speaker.
23. The table `speaker` holds at most one person for each claim: the person who says the passage of the claim, as its reader named them.
24. The latest accepted submission of a claim decides its row. A finding without a speaker leaves an existing row as it is. A finding whose person stays undeclared leaves it as it is too.
25. The speaker and its checks hold for the findings of an extract task and of a review task. A review task writes the speakers that the findings of its last call name, when it compares its findings (section 11.1).
26. The standing name of a person is the name of its latest declaration in force. The standing role of a person is the role of its latest role claim in force. The standing authority is the authority of its latest authority claim in force. The latest claim has the latest recorded time, then the largest claim id.
27. A lookup and the export both show the standing role and authority. One pure function gives them from the claims in force.
28. In the export, a role or authority claim that gives another value than the standing one is not exported, with the reason conflict. Its entry names the claim of the standing value as the selected claim. A person without a role or authority claim in force takes the value of its latest stale claim. A lookup orders the role claims and the authority claims of a person the same way: the standing claim, then the other claims in force from the latest, then the stale claims from the latest.
29. A list of the persons of a meeting, such as a header that names each attendee with a role, is not parsed. The reader states each person and its role as findings with a passage.
30. `atlas_track_transcript` also takes a folder. It tracks each file below the folder as one transcript, as item 2 says for a file. It does not enter the folders that the read of a repo does not enter. The name of each transcript is the path of its file below the folder, without its suffix. The tool ignores a given name for a folder. The given labels hold for each transcript of the folder.
31. A file below the folder that is not UTF-8 text, or that the registration refuses for another reason, is left out. The tool result gives the count of transcripts, one line for each, and each file left out with its reason.

### 8.5 Coverage
1. The table `coverage` records each part of each tracked source at its latest read: read, skipped with a reason, or failed with a reason. Each read of a source replaces its rows.
2. A part is a file, named as its document: the key, `/` and the path. A folder that the read does not enter is a part too, named with a `/` at its end. The files below it are not listed.
3. The reasons of a skipped part, a closed list:
    1. `excluded`: a folder whose name is on the list of excluded directories or starts with `.` (section 8.1, item 6).
    2. `ignored`: a folder or a file that git or a .gitignore file ignores.
    3. `not_selected`: a file of a repo that no chosen file pattern names. Every file of a repo without patterns is not selected.
4. The reasons of a failed part, a closed list:
    1. `not_text`: a chosen file that holds a zero byte or is not UTF-8.
    2. `unreadable`: a chosen file that the system refused to read.
    3. `missing`: the path of a document source, or the rows file of a system that was never imported, is not there.
    4. `refused`: the catalog import refused the rows file.
5. A file named in a pattern is read wherever it is, so an excluded folder can be skipped while a file in it is read.
6. The rows file of a system is deleted after its import. A missing rows file of a system that was imported before leaves the coverage of that import as it is.
7. A system's coverage lists its rows file and each definition that the import kept. A transcript's coverage is its document, read at registration.
8. `atlas_coverage` lists the coverage of the project, of every source or of the given keys: first the counts by status, then each source with its parts, read first, then skipped, then failed, each with its reason. It is paged like the other paged tools.
9. The gap report of the export lists each part that was not read (section 15.7).
10. `atlas_untrack` removes the coverage of the source in the project. `atlas_coverage` and the gap report list only the parts of sources that are tracked now.

## 9. Database
1. The database file is the store (section 9.2). It holds three groups of tables:
    1. The records: `project`, `default_glossary`, `document`, `claim`, `reading`, `kept` and `verdict`.
    2. The index: `mention`, one table per statement type, and the state column of `claim`. A build tool keeps it current in the transaction that adds the records. A declaration adds a row of `thing`. A glossary declaration also adds a row of `glossary`, and a category declaration a row of `category`. The other new statements have the tables `concept_glossary`, `concept_category`, `abbreviation` and `usage`.
    3. A classification declaration adds a row of `thing` and a row of `classification`. The statements of section 4.3 have the tables `system_kind`, `owner`, `primary_key`, `foreign_key`, `dataset_index` and `classification_assignment`.
    4. A primary key and an index have one row per field, with the position of the field in the list, from 1. A foreign key has one row per pair of a field and the field that it refers to at the same position.
    5. The ledger: the tables `task`, `lease` and `source_match`. A task points at its document revision. No record points at the ledger.
    6. The tracking: the table `tracked` (section 8.1). No record points at it.
    7. The coverage: the table `coverage` (section 8.5). Agent SQL and the export can read it.
    8. The persons and speakers: the tables `person`, `person_role`, `authority` (section 4.5) and `speaker` (section 8.4). Agent SQL, `atlas_query`, `atlas_schema` and the export can read them.
    9. The inferences (section 19): `rests_on` holds one row for each claim that an inferred claim rests on. `inference_mark` holds the marks of inference runs on inferred claims, `withdrawn` or `restated`, in the order of its id. `inferred_in` holds, for each run of an infer task, the lease of the run, the dataset of the task and each inferred claim that the run stated.
    10. The open forms (section 4.7): an open element declaration adds a row of `thing` whose `kind` is `open_element` and whose `name` is the name as written. The key holds the kind name. An open field value adds a row of `open_field`, and an open relation a row of `open_relation`. Agent SQL can read them.
    11. The builds: the table `build` (section 9.4). No record points at it. Agent SQL does not read it.
2. All SQL in Python goes through SQLAlchemy 2. Tables are declarative ORM classes in one module, with a naming convention and explicit SQL types. Statements are Core statements built from these classes and run on a `Connection`. No `Session` is used.
3. Statement builders are pure functions. Functions that take a `Connection` run the statements and map rows to dataclasses or Pydantic models.
4. Each column whose meaning is not clear from its name has a comment. The schema tool prints the tables, columns and comments from the metadata.
5. Alembic owns the schema. The server runs Alembic from code, without an ini file, when it opens the database for the first time in a process. The migration runs inside one immediate transaction. After the migration, a foreign key check runs.
6. The view `rule_in_scope` is created in a migration. Python code refers to it through a table object in a separate metadata, so Alembic does not compare it.
7. WAL. Writer immediate. Reader read-only snapshot. Agent SQL time and size bound.
8. The server's lifespan holds the engines. It disposes them at the end. An engine whose migration failed is disposed, and the next open migrates again.
9. Programs can read the database with any SQLite client. The records hold each claim and verdict as JSON in `record`, beside plain columns. The table `schema_description` says in words what each table, view and column holds (section 9.3).
10. Migration 0013 adds the tables of section 4.3 and their indexes. It moves no row and changes no row. Two migrations of one store give equal stores. It has no downgrade.
11. Migration 0014 adds the kind of each document revision and each tracked source, the readers of each reading, the path of a tracked source, and the tables `coverage`, `person`, `person_role`, `authority` and `turn`. It gives each earlier row its value by the rules of sections 7.2 and 8.2, and leaves every other value as it was. The new tables start empty. Two migrations of one store give equal stores. It has no downgrade.
12. A migration runs with foreign keys on. Migration 0014 adds the columns `kind` of `document` and `readers` of `reading` with the empty text as a default, gives each row its value, and then builds each of the two tables again without the default, under deferred foreign keys. The schema of a migrated store then equals the schema of `orm.py` for those tables.
13. A reading whose revision has no document row gets version 1 of the extractor as its readers: the extractor reads every document that a script does not read whole.
14. Migration 0015 adds the tables `open_field` and `open_relation` and their indexes. It moves no row and changes no row. The new tables start empty. Two migrations of one store give equal stores. It has no downgrade.
15. Migration 0017 adds the tables `rests_on` and `inference_mark` and their indexes. It moves no row and changes no row. The new tables start empty. It has no downgrade.
16. Migration 0018 adds the column `reasoner` of `task`, the reasoner version that planned an infer task, and the table `inferred_in` with its index. It moves no row and changes no row. The column of each earlier task is empty and the table starts empty. It has no downgrade.
17. Migration 0020 changes one comment only: an input of a formula can be an open element. It moves no row and changes no row.
18. Migration 0021 adds the table `schema_description`. It moves no row and changes no row. Its downgrade drops the table.
19. The default of `task.retries` is 0 in the store and in `orm.py` alike. Migration 0003 gave each store the default 0, so no store holds another default. The schema of a migrated store equals the schema that `orm.py` creates, column defaults included.
20. Migration 0023 adds the table `speaker` and drops the table `turn`. A claim whose passage lies in one turn of its revision gets the person of that turn as its speaker. A passage that lies in more than one turn, or outside every turn, gets no row. The migration loses no claim. Its downgrade adds an empty table `turn` and drops the table `speaker`.
21. Migration 0024 adds the table `build` and its index. It moves no row and changes no row. The table starts empty. Its downgrade drops the table and loses only the builds.

### 9.1 Transactions
1. A build tool runs its reads and its writes in one immediate transaction of the writer engine. Records, index rows and task state change together.
2. A build tool reads files, such as sources, before its transaction starts.
3. A lookup tool reads in a transaction of the reader engine. The read holds no write lock.
4. Claims are added first, then verdicts, then readings. A claim whose id the database holds is skipped.

### 9.2 The store file
1. The store is one SQLite file. It depends on no repository and on no skill.
2. Its default location is `atlas.sqlite` in the data directory of the user. The user setting `atlas_store` in `settings.yaml` of the data directory names another location, as an absolute path. A change of it takes effect when the server starts again.
3. A store never lies inside a tracked source, so that no build reads it as part of a source. A tracked source here is the directory of a tracked repo, or the file or folder of a tracked document source or transcript, of any project, after links are resolved.
4. When the server opens a store that lies inside a source that the store tracks, each tool that uses the store refuses. The refusal names the location and the key and path of the source. It names the remedy: the user setting `atlas_store` in the settings file, with the path of that file, and that the change takes effect at the next start. `get_settings` still answers.
5. Tracking a repo, a document source or a transcript whose directory or file is or holds the store is refused with the same words. It names the location of the store and the path of the source.
6. A path of a copy or of an export inside a tracked source is refused with the same words.
7. These checks read the tracked sources through a read-only connection, so that no check waits for a writer.
8. The end of a run is an `atlas_progress` call that finds no open task, or the export of `atlas_build_report` (section 15.10). The build's report step calls `atlas_build_report` after the last write of the build. A call before a build also finds no open task; a checkpoint then does no harm.
9. At the end of a run and before each export, the server runs a truncating checkpoint of the write-ahead log. It waits one second at most for other connections. When a reader or a writer still holds the log, the tool does not fail: its answer ends with a line that says that the log is not truncated. The store loses nothing: the log holds the rest.
10. `atlas_copy` writes the whole store as one SQLite file at an absolute path that the user gives. It runs `VACUUM INTO` in one read transaction, so the copy is the store at one moment while other connections write. The copy is in rollback journal mode: one file, without a log.
11. `atlas_copy` refuses a path at which a file exists, and names the path. It never replaces a file.
12. The answer of `atlas_copy` names the file, its size in bytes and its count of claims.
13. Any SQLite client opens a copy and reads each record. The server opens a copy as a store.
14. A copy holds every table of the store file: the records, the index, the ledger, the tracking, the coverage, the persons and speakers, the inferences and the open forms of section 9.1. Only the index for search by meaning (section 14.2) is outside the store and outside a copy; a server that opens a copy builds it again from the copy when its stamp differs.

### 9.3 Schema version and description
1. The schema version is the revision in the table `alembic_version`. Alembic writes it. No other number states it.
2. The table `schema_description` holds one row for each table and view of the store, with the empty text as the column, and one row for each of their columns. Each row says in plain words what the table, view or column holds. `alembic_version` and the view `rule_in_scope` are described too.
3. The comments of `orm.py` are the one source of the description. Each table, view and column has a comment there. A test fails when one has none.
4. When the server opens a store, after the migration step, it compares the stored description with the description of the code through a read-only connection. It writes the description only when they differ. An open of a store with equal words writes nothing.
5. A change of a comment needs no migration: the next open writes the new words. A change of a table or a column still needs a migration, by the repository rule.

### 9.4 The record of a build
1. The table `build` holds one row for each build of a project: an increasing id, the project, `since` and `until`. Both times have the form of the recorded time of a claim.
2. The window of a build is the time after `since` up to `until`, `until` included. The first build of a project has no `since`, so its window starts with the first claim.
3. `atlas_build_report` writes the rows. A call reads the latest build of the project. It writes a new build when the project has none, or when a claim of the project, or a verdict on a claim of the project, was recorded after the `until` of the latest build. The new build has the `until` of the latest build as its `since`, and the time of the call as its `until`. Else the call takes the latest build and writes nothing.
4. So a second call without a change between the two gives the same report and writes nothing.
5. The time of the call comes into the service as the time of a claim does: the tool reads the clock and passes it.
6. A claim recorded in a window belongs to that build. A concept is new in a build when no claim about it was recorded before the window, and a claim about it was recorded in it.

## 10. Units and tasks
1. A unit is a window of numbered lines of one document at one revision.
2. A unit's text comes from one of these sources:
    1. A file below the root directory of a system or codebase. The document name is the home key, `/`, and the file's relative POSIX path.
    2. A definition of a view or routine from a catalog import.
    3. A rendering of one dataset. The document name is the dataset's key.
    4. A file of a document source (section 8.3).
    5. A transcript (section 8.4).
3. The `document` table keeps each revision with its text, the key of the thing it is about, its kind (section 8.2) and its reader. A script reads a catalog rows file whole, so its reader is `script` and it gets no task. Every other document's reader is `agent`.
4. The planner decides the units. `atlas_map` lists each document whose reader is `agent`, whose latest revision has text and no extract task that is not superseded. `atlas_plan` takes named batches of slices. Each named document must be in the map, and its slices must be in range, apart, and cover each non-blank line. A batch name with open tasks is refused. Line numbers are the document's own line numbers.
    1. `atlas_map` gives the part of each document of a codebase, or says that it belongs to no part (section 4.11). It reads the parts in a transaction of the reader engine.
    2. `atlas_plan` refuses a plan while a document of a tracked codebase that waits for a plan belongs to no part. The problem gives the count of such documents and names `atlas_declare`, which declares parts, and `atlas_survey`, which counts the files that no part covers.
    3. `atlas_plan` accepts a batch that holds documents of several parts. A document source and a transcript need no part.
5. A task is one unit, a kind (`extract`, `review` or `infer`), a batch and a position in it. One agent works one batch in position order. A review task takes the batch and position of its extract task.
6. A task names a document revision, so a worker and its verifier read the same text, also after the file changed.
7. The same document, revision, lines and kind give no second task. A superseded task is pending again, in the new batch, when a plan names its unit again.
8. The rendering of a dataset shows its names and descriptions, the processes that write it, its dataset-level sources with the transformation, the rules in force, and one line per field with types, names and descriptions. Claims that cite the rendering itself are left out of it. Inferred claims are left out of it too, so an extraction of a rendering never turns an inference into a passage. The rendering is the atlas's own text, so the task of a rendering gives only meanings: a meaning of the dataset for each declared concept whose instances its rows are, and a meaning of each field that stores a declared concept. Each other finding of the task repeats a claim that the atlas holds, and the extraction boundary leaves it out (section 11.4, item 19).
9. A claim-task result gives the lease id, the document, the thing it is about and the unit as numbered lines. It then lists declared things by key, at most `listed_keys`:
    1. For a file unit: the systems and codebases, the concepts whose name occurs in the unit text, and the other declared things that the unit names. Each listed dataset has its field names and the rules in scope, with key, status and expression.
    2. For a dataset rendering: all concepts, and the other declared things that the rendering names. It does not repeat the fields and rules of the rendered dataset.
    3. For a review task: also the processes and rules that the claims of the unit declared.
    4. For a unit of a repo whose system is mapped (section 8.1, item 8): the start of the key of each dataset that a statement reaches when it names no connection. Then the connections that hold for the repo and the scopes of each system.
    5. The names of the open forms that the store holds, so that an agent reuses them (section 4.7): each open element kind name, open relation kind and open field name with its count of claims in force, most used first, then by form and name. It lists at most `listed_open_names`, then one line with the count of the others and the name of the gap report, which lists them all. The claims in force give the names, not the thing rows.
    6. For an infer task: the claims in force about the dataset and its fields, each with its id and its statement, an inferred one marked `(inferred)`, each process that writes the dataset or a field of it with each access claim in force of that process, and the datasets where the upstream trace of the dataset stops, with the declared fields that no derivation gives when a derivation gives some, and the mark `has its own task` on another dataset that has an infer task (section 19.4). For a dataset of a group of merges, each part covers each member of the group and the fields of each member (section 19.4, item 3).
    7. For an extract task of a dataset rendering: one line that says that each field line needs an answer, and that names the argument `lines_without_concept` of `atlas_submit_findings` (section 11.4, item 20).
    8. For a unit of a file of a codebase: the context, under a header that says that it is no evidence. The context is the selected description of the codebase, then the key and the selected description of the part that holds the file (section 4.11). A missing description of the codebase is left out. A part without a description is left out. The extractor and the verifier use the context to read the unit. A finding still cites lines of the unit, never the context.
10. Budget of a run. The setting `run_budget_lines` is the most lines of source text that the extract tasks of one run hold. Without it a run has no limit. No step asks the user.
    1. The lines of a document are its waiting lines: its non-blank lines in no extract task. A plan covers each waiting line of each document that it names, so the lines of a plan are the sum of the waiting lines of those documents.
    2. With a budget, one call of `atlas_plan` plans the whole run. A second call is refused while an extract task is open.
    3. A plan is within the budget when its lines are at most the budget, or when it names one document only. A document larger than the budget is still read, alone.
    4. `atlas_map` lists the waiting documents by the earliest reading of the revision that waits, then by document name. This order holds with and without a budget. So a document that an earlier run left out comes before a document that was read later. With a budget, `atlas_map` lists the leading documents that fit the budget, at least one, then a budget line with their counts of documents and lines, then the documents over the budget, which wait for the next run.

### 10.1 Task states

| State | Kind | Meaning |
|---|---|---|
| pending | extract, review, infer | Waits for a worker. |
| claimed | extract, review, infer | A worker holds a lease and must submit findings, or inferences for an infer task. |
| judging | review | The verifier must judge the claims it did not reproduce. |
| done | extract, review, infer | The task ended with records. It keeps its worker. A task whose attempts ran out after it kept findings records the count of dropped findings in its problems. |
| failed | extract, review, infer | The last refusal used the last attempt, and no finding of the task was accepted. It keeps its problems. A failed extract task has one retry left until another agent claims it (section 10.2). |
| superseded | extract, review, infer | The document was seen at another revision before the task ended. The task ended without a result. Progress counts it apart from failed tasks. |

Each state is a separate type. A stored row that lacks a field its state needs raises an error.

### 10.2 Leases and attempts
1. A worker claims the open task of a kind with the lowest position in its batch. An open task is pending, or claimed or judging with a lease older than the lease time. For an extract claim, a failed extract task with its retry left is open too, for a worker whose agent name differs from the worker that failed it.
2. Each claim writes a new lease. The id that the claim result prints is the lease id.
3. A submission under a lease that is not the latest lease of its task is refused. A submission to a superseded task is refused with a text that says that the document changed.
4. A judging task that another worker claims starts again in state claimed. Its list of claims to judge is cleared. Verdicts and claims of the earlier lease stay.
5. A worker never gets the review task of a unit whose extract task it held last, by agent name and model.
6. A submission with a refused finding or judgment adds one attempt. A submission whose findings are all accepted adds none.
7. The refusal that reaches the attempt limit ends the task: done when the task kept at least one finding, failed when it kept none. Dropped findings are counted in the task's problems.
8. A submission whose arguments do not parse also costs an attempt if its task id parses, except as section 11.4 says. Its findings that parse on their own are checked and accepted as in any submission.
9. A submission with zero findings is valid. It completes the task.
10. The ledger keeps the claims of the findings accepted so far in `accepted`. A new lease of a review task clears them.
11. Each change of a task checks that the state, lease, lease time and attempts are as the caller read them.
12. A failed extract task gets one retry. The claim that takes it counts the retry in `retries` and gives it a fresh set of attempts. The atlas skill starts the verifier, on the top model, with task kind `extract` for each batch that holds such a task. A task that fails again stays failed. A review task gets no retry.
13. When the document is seen at another revision, a failed extract task with its retry left ends as superseded, like an open task.
14. A worker that holds a claimed task of the kind and the batch, by agent name and model, under a lease within the lease time, gets that task again when it claims. The answer gives the task with its lease id and its context, as the first claim gave them, after a first line that says that the worker holds the task already and since when its lease runs. The claim writes no new lease and hands no second task. A judging task is not handed again this way.
15. The rule is safe only when one worker works one batch. Two workers with one agent name and one model in one batch get the same task.

### 10.3 Settings

The defaults are in `AtlasSettings` in `settings.py`. The location of the store is the user setting `atlas_store` (section 9.2).

| Setting | Meaning |
|---|---|
| `lease` | How long a worker holds a task. |
| `max_attempts` | Refusals after which a task fails. |
| `listed_keys` | The most keys in a claim-task result. |
| `listed_problems` | The most problems in a refusal. |
| `listed_open_names` | The most names of open forms in a claim-task result. |
| `listed_matches` | The most keys in an `atlas_find` result. |
| `listed_facts` | The most lines of facts in an `atlas_about` or `atlas_rules` result. |
| `listed_contents` | The most contained things in an `atlas_about` result. |
| `listed_assets` | The most datasets and fields that store the concept in an `atlas_concept` result. |
| `listed_steps` | The most derivation lines in a trace. |
| `listed_gaps` | The most gap lines in a trace. |
| `listed_words` | The most words of field names in an `atlas_concept_candidates` result. |
| `query_rows` | The most rows of one SQL statement from an agent. |
| `query_line_width` | The most characters of one row of an agent's SQL result before the row is cut. |
| `query_time` | The longest run of one SQL statement from an agent. |
| `search_time` | The longest wait for the search index, in `atlas_find` or after a build tool. |
| `run_budget_lines` | The most lines of source text that the extract tasks of one run hold. Unset: a run has no limit (section 10, item 10). |

## 11. Boundaries
Each boundary parses its input and checks it before a record is written. One problem refuses the whole input, apart from the findings of an extraction (section 11.4). A refusal lists every problem, each with its position. All problems come back in one pass.

| Boundary | Caller | Accepts | Refuses |
|---|---|---|---|
| Extraction | An extracting agent or a verifier, on a claimed task. | Findings: one statement, a line range and a quote each. Declarations of every kind of thing, and all other statement types apart from an authority and a same-as statement. A declaration whose key path holds a container that no claim declares: the atlas states the container (section 19.5). From a unit of a dataset rendering, only meanings: each other finding is left out without a problem (section 11.4, item 19). | A statement that does not parse, a key check of section 11.6 included. Lines outside the unit. A quote that is not in the cited lines (whitespace is ignored). A speaker on a passage that is not of a transcript, or whose label is not in the text up to the last cited line (section 8.4). A mention of an undeclared thing that no declaration of the submission holds on its key path. A process path that breaks the path rule (section 11.3). A new rule that repeats a rule in scope (section 11.3). A missing rule scope on a derived dataset (section 12). An authority. A same-as statement. A declaration of a codebase that another project declared. A category check of section 11.5. On an extract task of a dataset rendering, a field line without an answer (section 11.4, item 20). |
| Review | The review script, after a verifier's findings pass the extraction boundary. | See section 11.1. | As for extraction. |
| Judgments | A verifier, on a judging task. | One judgment per listed claim: upheld with method `stated` or `implied`, or rejected with a reason and an optional replacement. The listed claims are read by the ids that the task lists. | A claim that is not listed. A listed claim without a judgment. Two judgments of one claim. A replacement that is not a claim of the unit or a listed claim, or the judged claim itself. A second submission of findings, with a text that says to submit the judgments. |
| Controlled declarations | The orchestrating agent, for a person. | Declarations of all kinds, classifications and parts of a codebase included, names, descriptions, concept relations, concept glossaries, concept categories, abbreviations, usages, rule scopes, system kinds, owners, primary keys, foreign keys, indexes, classification assignments and same-as statements, with a report as evidence. The producer is the agent. | A statement that does not parse, a key check of section 11.6 included. A mention of an undeclared thing. A category check of section 11.5. Any derivation, access, meaning, formula or gap. A part declaration that gives a prefix that another part of its codebase holds (section 4.11). |
| A person's verdicts | The orchestrating agent, with the person's name. | Judgments on any claim that the index holds. A replacement can be any such claim. The producer is a person. | An id that the index does not hold. Two judgments of one claim. A claim that replaces itself. |
| Judgments of the matcher | The matcher agent. | Judgments of pairs of declared concepts, each with one of six answers and a reason. Each becomes an inferred concept relation (section 14.1.1). The producer is the agent. | A judgment whose two concepts are one key. A concept without a concept declaration in force. A pair that one group of merges holds. A pair of groups of merges that a concept relation in force links. A pair of elements that the input names twice. A relation of the pair of elements that a claim states that a person rejected. A concept without a definition in force. |
| Catalog import | The import script. | A rows file of one declared system (section 11.2). | A row that does not parse, an empty text, an unknown member, a row of another system, a thing declared twice in the file, a second system row, a second primary key of one dataset, a second index of one name on one dataset, a column named twice in one list, a mention of an undeclared thing. Each problem names its line. |

1. A problem about an undeclared thing suggests up to three declared keys of the same kind with the same last name.
2. A slug field says in its schema and in its error that it takes the bare name.
3. Each build tool refuses a project that `atlas_locate` did not add. Each lookup tool refuses an atlas without claims.
4. `atlas_declare` refuses a statement that does not parse alone. When the other arguments parse, it records each statement that parses and lists the problems of the others, as `atlas_submit_findings` does. A check of a single statement, such as a thing that is not declared, refuses that statement and the statements that need it (section 4.7, item 17). A codebase of another project still refuses the call.

### 11.1 Review
1. A claim belongs to a unit in two cases:
    1. It cites lines of the unit at the unit's revision, and the latest reading of its document does not keep it for another revision.
    2. The latest reading of its document keeps it, and the unit is the first unit of the latest revision, in the order of lines, whose text holds its quote. A kept claim belongs to one unit only. One function decides this for review planning and for the claims of a unit.
2. Review tasks are planned for the extract units that hold unverified passage claims of agents or people. A kept claim is reviewed in the one unit that it belongs to. A script's claims are not reviewed.
3. A unit gets one review task. The claims that its verifier adds stay unverified.
4. The verifier gets the unit text and the declared things that the unit names. It also gets the keys of the processes and rules that the claims of the unit declared. It sees no derivation, access, meaning or rule scope of a claim.
5. The verifier extracts again. Its findings pass the extraction boundary. The ledger keeps its accepted findings until none is left to correct or the attempts run out. Only then does the script compare. After that, the task is done or waits for judgments, and it takes no more findings.
6. The script compares the verifier's statements with the claims of the unit that the verifier did not produce. A verifier never upholds its own claim.
7. The comparison key of a statement ignores each difference of whitespace in text. It also ignores an optional field that only copies source text and without which the statement is the same statement: the data type, the nullability and the default value of a field declaration and the expression of a derivation. A required text field counts. A condition that an agent writes counts too: the expression of a rule declaration and the restriction of a meaning. `deleted_at is null` and `deleted_at is not null` are two statements.
8. An unverified claim whose statement the verifier reproduced gets `Upheld` with method `reproduced`.
9. A statement of the verifier that no claim of the document holds (section 7.1), in the text of the unit, becomes a new claim by the verifier.
10. Each unverified claim that the verifier did not reproduce goes back to it as one line. The result also lists the verifier's new claims with their ids. The task is then judging.

### 11.2 Catalog import
1. The rows file is JSON Lines. Each row has `kind` and `system`. Each row but a system row has `path`. Kinds: `system`, `dataset`, `field`, `primary_key`, `foreign_key`, `index` and `routine`.
2. A system row gives a system kind with its optional product, an owner, or both. A dataset row gives a dataset declaration, an optional description and an optional owner. A field row gives a field declaration with an optional data type, nullability and default value, and an optional description. A routine row gives a process declaration in the system, and an optional description. A primary key row gives a primary key. A foreign key row gives a foreign key with its optional constraint name, never a join (section 4.4). An index row gives an index.
3. Each claim cites its row as a passage. The quote copies only the members of the row that show the statement.
4. The source text of a view or a routine is written to a definition file. Each definition file gets extract tasks.
5. The producer is the script `catalog-import`.
6. A new export with any change is a new revision of the rows file. A claim of the earlier revision whose quote occurs in the new revision is kept (section 7). The other claims of the earlier revision go stale. The import adds a claim only for a statement that no claim of the rows file holds (section 7.1).

#### 11.2.1 Rows file format
1. One JSON object per line. Only a line feed ends a line. Blank lines are skipped, and line numbers count every line of the file.
2. One file holds the catalog of one system that the atlas already declares. Each row names that `system` by its name, without `system:`. The name is taken as written and put in its key form (section 3, item 9).
3. `path` is the list of names from the system to a dataset or routine, as the catalog spells them, at any depth: for example database, schema and table.
4. The row kinds and their members:

| `kind` | Thing | Required | Optional |
|---|---|---|---|
| `system` | The system of the file. At most one row. | `system`, and `system_kind` or `owner` | `system_kind` (`relational_database` for a relational catalog), `product` (the database product, only with `system_kind`), `owner` |
| `dataset` | A table or a view. | `system`, `path` | `description` (the comment), `definition` (the SQL of a view), `owner` |
| `field` | A column. | `system`, `path` (of its dataset), `field` | `data_type` (as the catalog reports it), `nullable` (false for NOT NULL), `default_value` (as the catalog reports it), `description` (the comment) |
| `primary_key` | The primary key of a table. At most one row per table. | `system`, `path`, `fields` in key order | |
| `foreign_key` | One constraint. | `system`, `path` and `fields` of the referencing dataset, `target_path` and `target_fields` of the referenced dataset, both lists in key order | `name` (the constraint name) |
| `index` | One index of a table. At most one row per name of a table. | `system`, `path`, `name`, `fields` in index order, `unique` (true or false) | |
| `routine` | A stored procedure or function. | `system`, `path` | `description`, `definition` (its source) |

5. Leave out an optional value or give null. Empty text is refused, so an export query turns an empty comment into null. An unknown member is refused.
6. A row may mention a dataset that another line of the same file declares.
7. One bad row refuses the whole file.
8. The quote of a claim copies the members that identify the row and those that show the statement, never a definition.
9. The fields of a key, a foreign key or an index are column names of the row's dataset. Each must be declared by a field row of the file or by the atlas. A list names each column once.

### 11.6 Key checks
1. The statement types hold these rules, so each boundary refuses a statement that breaks one:
    1. A field list of a primary key, a foreign key or an index is empty.
    2. A field list holds fields of more than one dataset.
    3. A field list names a field twice.
    4. The two field lists of a foreign key differ in length.
    5. A name of an open list has no character that is not blank, or is longer than section 4.6 allows. A name of a closed list is not one of its members.
    6. A name or a description is about a classification.
2. A key, a foreign key or an index that names an undeclared field is refused, as any mention of an undeclared thing.
3. A classification assignment whose classification is not declared is refused in the same way.

### 11.3 Names that the extraction boundary checks
1. A process that a finding declares with a codebase as home, on a file of that codebase, has the segments of the file's relative path as the first names of its path. The boundary refuses another path. The problem prints the expected first names.
2. A file that creates a database routine declares a database process. Its home is the system, and its path is the qualified name, split at the dots.
3. A new rule whose expression equals the expression of a rule in scope, of either status, on a dataset that the submission mentions is refused. A field stands for its dataset. The comparison ignores whitespace and letter case. The problem names the existing rule.

### 11.4 Findings one by one
1. The extraction boundary checks each finding. A finding with no problem of its own is accepted. A finding with a problem is refused with its problem lines.
2. A finding that mentions a thing that only refused findings of the same submission declare is refused too. Its line names those findings. The check repeats until no finding is refused anew, together with the rule check (section 12) on the findings that are left.
3. An extract task writes the accepted findings as claims at once, in the same transaction. A review task keeps them until the comparison (section 11.1).
4. The result counts the accepted findings and lists the problems of the refused ones. The worker submits again only the refused findings, corrected. A repeated finding that the atlas already holds adds nothing (section 7.1).
5. When a finding is refused, the result says that the task is still open. It says that the task is done when the worker submits again: the corrected findings, or an empty list when none is left. It says that a finding that the worker cannot correct is submitted as a gap or in an open form. It gives the attempts left.
6. A tool of a worker ignores a top-level argument that it does not take. The result carries a note that names the argument and says that it was ignored. When the name of an argument of the tool is close to the ignored one, the note names it. An ignored value that is a JSON string of a list or an object is read as that list or object. In `atlas_submit_findings`, an ignored argument that holds a list or an object with content keeps the task open. The findings of that call that parse are stored, each accepted claim once in the task. The ignored argument costs no attempt, and the call does not extend the lease. A refused finding in the same call costs one attempt, as in each other submission. The first line of the result of a call without a refused finding says that the task is still open. The next lines hold the notes and say to submit the statements in `findings`, or to submit an empty `findings` list to end the task. In `atlas_submit_judgments`, such an argument keeps the task open and the call records no judgment, because the judgments of a task are recorded as one complete set; the result says so. In `atlas_submit_inferences`, the findings of an infer task are one complete set. Such an argument keeps the task open and the call records nothing, costs no attempt and does not extend the lease. The first line of its result says so. The next lines hold the notes and say to submit all findings in `findings`, or to submit an empty `findings` list to end the task. A wrong task id or an ended lease gets the usual refusal. Another ignored argument is not a refusal: when no finding is refused, the task is done. Its note stands before the line that says that the task is done. `atlas_record_summaries` belongs to no task: it records the summaries that it takes, with the notes. `atlas_record_verdicts` is a person's tool and refuses an argument that it does not take.
7. A submit tool of a worker reads a list or a mapping sent as a JSON string as that list or mapping.
8. A call to a submit tool of a worker that fails before a finding or a judgment is read costs no attempt: a missing argument, a misnamed argument, or a list argument that is not a list. Each other refusal costs one attempt.
9. A tool of a worker and `atlas_record_verdicts` answer arguments that do not parse with one problem line for each problem text, in words. Problems that have the same text after the location share one line. The line names each location of the problem, apart by `, `. Locations that differ only in one position of one list, and whose positions follow each other in steps of one, are one location with the range `<first>-<last>` at that position. A location holds at most one range. Locations that differ in two positions stay apart. The lines keep the order of the first location of each text. The parts of a line are in the order of the first location of each part. A problem text with one location gets the line that it had before the grouping. The notes of a tool of a worker stand before the problem lines. Each problem line starts with `- `, then the location, `: ` and the problem. A value that is not a list, not an object, not a text or not a whole number, an empty text and a missing argument each get their problem in words. No problem line carries the type prefix of the parsing library. A finding that is not an object gets a problem that says what a finding is. A location names the argument, the position, the field and the mapping key as the caller wrote them, and the kind of a statement. It holds no part that the parsing library adds for a validator or a union branch. Such a part is a label of the parsing library: a lower case word with optional hyphens, then a text in brackets that ends the part. Or it is a scalar type name: `none`, `str`, `int`, `float` or `bool`. Or it is the name of a record class of the server. Each other part is printed as the caller wrote it. The problem of the empty branch of an optional value is left out when the same location holds another problem. The length problem of a list is left out when an item of the list holds a problem.
10. The result of a submit tool counts the new claims and, apart from them, the accepted findings whose statements the atlas held already. A count of one takes the singular form of its noun. In a review, the findings that the atlas held already include those that uphold a claim.
11. The result of a submission that stated path containers holds one note. It names each container that the submission stated. A container that a claim in force declares already gets no note (section 19.5). The note is worded by the count of containers.
12. A declaration of the submission makes its element and the containers on its key path known to the other findings only when it becomes a claim in force or stands for one. A declaration that repeats a claim out of force adds no claim and stays out of force: a claim with its id that is rejected or stale, or a rejected claim with its statement whose quote the unit still holds. A finding that mentions what only such a declaration declares is refused. Its problem names the declaration and the cause.
13. A review task keeps its findings until the comparison. The declarations among the findings that the task holds count as declared for each later call of that task, with the containers on their key paths, under the rule of item 12.
14. A key of a kind that a reference does not take is refused in words. The problem names the key forms that the reference takes and the kind of the key.
15. An extractor and a verifier can declare each kind of thing as a finding with a passage: a system, a codebase, a concept, a glossary, a classification and a person among them. They can put a concept in a glossary. Such a finding passes the same checks as each other finding.
16. Three limits stay. A finding cannot state an authority: only the user states one (section 4.5). A finding cannot state a same-as statement: a reader does not merge two keys. A finding cannot declare a codebase that another project declared (section 8).
17. A finding of an authority or of a same-as statement does not parse. Its problem line says in words why. A finding that declares a codebase of another project is refused. Its problem says that the codebase belongs to another project.
18. A finding can mention a system that a finding of the same submission declares. The declared system then has a claim in force, so the atlas states no path container for it (section 19.5).
19. A unit whose document has the source kind `rendering` accepts only findings of the kind meaning. Each other finding of such a unit is left out before any check. Leaving it out is not a refusal and uses no attempt. The result of the submission holds one note for the findings left out. The note gives their count and says that a rendering of a dataset gives only meanings. A submission whose findings are all left out is an accepted submission with no finding. The rule holds for each tool that takes findings for an extract task or a review task. Claims that cite a rendering and that the store held before this rule stay as they are.
20. An extract task of a unit whose document has the source kind `rendering` needs an answer for each field line of the unit. A field line is a line that renders one field of the dataset. The fields come from the description of the dataset that the rendering renders, and a line renders a field when it starts with the key of the field, as the rendering writes it. A field line has an answer when an accepted meaning of the submission has its field as the asset, when a meaning claim in force has its field as the asset, or when its line number is in the argument `lines_without_concept` of `atlas_submit_findings`.
21. A field line without an answer refuses the submission as a refused finding does. The accepted findings stay accepted, and the submission uses one attempt. One problem line names each field line without an answer, with its line number and the key of its field, and says to state a meaning of the field or to put its line number into `lines_without_concept`. After the attempt limit, item 7 of section 10.2 decides the task.
22. A line number in `lines_without_concept` that is not a field line of the unit is a problem of the same kind. Its line names the number. A line number whose field has a meaning in the same submission is such a problem too, because the two answers contradict each other.
23. `lines_without_concept` on a unit that is not a rendering is a problem of the same kind. Its line says that only a unit of a dataset rendering takes it. A review task of a rendering needs no answer for a field line, and it does not read `lines_without_concept`.
24. A call with an ignored argument that holds content (item 6) stores its findings and checks no field line. The next call without such an argument checks them.
25. The store keeps no record of `lines_without_concept`. It is an answer to the check, not a statement.

### 11.5 Category checks
The controlled declarations boundary and the extraction boundary check categories. A problem refuses the statement or the finding that has it.
1. A category whose parent is in another glossary does not parse.
2. A category that is its own parent does not parse.
3. A category whose parent chain returns to the category itself is refused. The chain follows the parents of the category declarations in force and of the same submission. A category with two parents in force follows both.
4. A concept category statement whose category is in another glossary than the concept is refused. The glossaries of the concept are those that its concept glossary statements in force and in the same submission give. Without one, they are the default glossaries of the projects of its declarations in force, and the default glossary of the submitting project when the same submission declares the concept.
5. An agent can state a concept, a glossary, a category, a concept glossary, a concept category, an abbreviation, a usage and each concept relation kind as a finding with a passage. A concept that an agent declares or links to a category is in the default glossary of its project unless a concept glossary statement gives another.

## 12. Rule check for derivations
1. A submission that derives a dataset, or one of its fields, from another dataset forms a dataset flow. A field stands for its dataset.
2. For each flow, the script gets the rules that a scope of their own requires on the source dataset or on its containers, as rule propagation (section 13) decides them. A rule that reaches the source only through derivations is left out.
3. For each such rule, a rule scope on the target dataset must exist, in the atlas or in the same submission. Any status answers.
4. If it is missing, each derivation of the flow is refused. The problem line names the rule, its expression, the source and the target. It asks for status `holds` if the process applied the rule, and `required` if not.
5. The check is a pure function. The caller passes in the required rules of each source.

## 13. How rules propagate
1. The walk starts at the thing. It follows containers (field to dataset to system) and the sources of derivations in force, of every transformation type.
2. A rule scope on a system with a field name applies to each dataset of that system that has a field of that name. Letter case is ignored.
3. For each rule, the nearest scopes decide:
    1. A scope on the thing or on one of its containers decides for the thing. The nearest one in the container chain wins.
    2. Only where no such scope exists, the sources of the thing and of its containers decide, by the same rule, recursively.
4. A rule is `required` if any deciding scope is `required`.
5. A `holds` scope ends a requirement from upstream on its path.
6. For the rendering of a dataset, derivations and scopes whose claims cite that rendering do not count.

## 14. Tools
All tools are in the `atlas` tool group of the shared server. Each atlas tool but `atlas_locate`, which finds the project, and `atlas_copy`, which copies the whole store, takes `project`, the id that `atlas_locate` returns, so a caller never needs to know which tools use it. A build tool requires it. A tool that does not depend on a project, such as a lookup or the export, accepts it as optional: a lookup reads the whole atlas. A given id that the store does not know is refused, with the message of a build tool, so that a wrong id never passes without notice.

| Tool | Caller | Purpose |
|---|---|---|
| `atlas_track_repo` | atlas skill | Declare and track a codebase by its directory (section 8.1). Reads no file content. Without patterns, returns the layout. Refuses a directory that holds the store (section 9.2). |
| `atlas_repo_files` | atlas skill | The layout of a tracked repo by file suffix and folder, and its patterns. Reads no file content. |
| `atlas_track_source` | atlas skill | Declare and track a system, with an optional rows file and the parts in use. Reads no file. |
| `atlas_track_documents` | atlas skill | Track a file or a folder of written text outside every repo as a document source, with its kind (section 8.3). Reads no file. Refuses a folder that holds the store. |
| `atlas_track_transcript` | atlas skill | Track a transcript, or each transcript below a folder, store its text now, and record the person, name, role and authority that the user gives for each label (section 8.4). Refuses the file of the store. |
| `atlas_coverage` | atlas skill | The parts of each tracked source at its latest read, by status, with counts first, paged (section 8.5). Writes nothing. |
| `atlas_map_connections` | atlas skill | Record which system and scope each connection identifier in code reaches, for every repo or for one, and the system of a repo for units that name no connection. |
| `atlas_tracked` | atlas skill | Tracked things with path, state and owner, declared concepts with definitions, claim counts by state. |
| `atlas_untrack` | atlas skill | Stop tracking a thing. Its claims, documents and tasks stay. |
| `atlas_estimate` | atlas skill | New, changed and unchanged files that a build of the tracked repos and document sources reads, and the stored transcripts that wait to be extracted. No model. Writes nothing. |
| `atlas_read_tracked` | atlas skill | Add the sources of each tracked repo and document source, import the rows file of each tracked system, record the coverage, and read again what a newer reader version reads (section 7.2). |
| `atlas_concept_candidates` | atlas skill | Glossary-like files and common words of field names. Only when the person asks to find concepts. |
| `atlas_locate` | atlas skill | The id of the project that holds a working directory (section 8). Adds the project and its default glossary when it is new. |
| `atlas_declare` | atlas skill | Record systems, codebases, concepts, glossaries, categories, classifications and other controlled statements that a person made, with the checks of sections 11.5 and 11.6. Records each statement that parses and lists the problems of the others (section 11). |
| `atlas_import_catalog` | any agent; `atlas_read_tracked` runs it | Import the rows file of one system, keep its definitions, delete the rows file. |
| `atlas_add_sources` | any agent; `atlas_read_tracked` runs it | Read matching text files below a root, write readings. |
| `atlas_add_datasets` | atlas skill | Render each dataset of a system, write readings. |
| `atlas_infer` | atlas skill | State the joins that field names, indexes named as foreign keys and primary keys show, without a model (section 19.3). Then state the joins that fields of the same name take, and withdraw each inferred gap whose subject is no longer where a trace stops. Then state each path container that no claim in force declares (section 19.5). Returns the counts of new joins, of earlier joins that still follow and of those that no longer follow, the count of inferred gaps that no longer follow, and the containers that it stated. The answer says to call it before the reasoners, after `atlas_add_datasets` for each system and before `atlas_plan_inference`. It also says to call it again after the reasoners until it states nothing new. |
| `atlas_survey` | atlas skill | The survey of a tracked codebase when it is added and before a plan: its folders, the held datasets and concepts that its text names, the other codebases that name the same datasets, its parts and the setup questions (section 14.5). Writes nothing. |
| `atlas_map` | atlas skill | Documents that wait for a plan, with line count, what each is about and its part, the oldest reading first. With a budget, a budget line separates the documents of this run from the documents over the budget (section 10, item 10). |
| `atlas_plan` | atlas skill | Extract tasks from the planner's batches of slices (section 10, item 4). Refuses while a waiting file of a tracked codebase belongs to no part. With a budget, one call plans the whole run, within the budget or of one document (section 10, item 10). |
| `atlas_plan_reviews` | atlas skill | Plan review tasks for units with unverified claims of agents or people. |
| `atlas_plan_inference` | atlas skill | Plan an infer task for each dataset rendering that has none at its latest revision and the current reasoner version, one batch per namespace (section 19.4). |
| `atlas_progress` | atlas skill | Task counts by kind and state, superseded tasks included, open batches, batches with failed extract tasks that have their retry left, failed tasks with their first problem and whether a retry is left, claim counts by state. With no open task it ends the run: a truncating checkpoint (section 9.2). |
| `atlas_record_verdicts` | atlas skill | Record a person's verdicts on claims. |
| `atlas_submit_matches` | matcher | Record the judgments of pairs of declared concepts as inferred concept relations (section 14.1.1). Returns the counts by answer and each pair judged the same, or the problems. |
| `atlas_claim_task` | extractor, verifier, reasoner | Claim the next task of a batch. Returns the lease id, the unit as numbered lines and the declared things that section 10, item 9 lists. A worker that holds a claimed task of the batch gets that task again (section 10.2, item 14). |
| `atlas_submit_findings` | extractor, verifier | Submit findings. Returns the accepted count, the problems, or the claims to judge. |
| `atlas_submit_judgments` | verifier | Submit one judgment per listed claim. |
| `atlas_submit_inferences` | reasoner | Submit the inferred findings of an infer task. Refuses each finding with its problem and keeps the others; a refusal uses an attempt (section 19.4). |
| `atlas_find` | atlas skill, subagents | Keys of things for words of a question, each with a reason (section 14.2). Optional `kind`. |
| `atlas_about` | atlas skill | Every claim about one thing that is not rejected, then the things it contains, then the count of rejected claims that it left out. A system shows its kind and owner. An asset or a concept shows its owner and its classifications. A dataset also shows the joins of its fields, its primary key, its indexes, and the foreign keys from it and to it. Each foreign key in force also shows as a join (section 4.4). For a concept without a concept glossary statement in force, a line names the default glossary of the project of each declaration. Last, each claim about the thing that this version does not recognize (section 5.1). |
| `atlas_upstream` | atlas skill | Derivations in force toward the origin, by step, the gaps where the trace stops, each cycle that the derivations of the trace form, and for a dataset the datasets where its upstream trace stops (section 19.4). The trace of a field follows the derivations of that field and the dataset-level derivations of its dataset. |
| `atlas_downstream` | atlas skill | Derivations in force away from the thing, by step, the gaps, and each cycle that the derivations of the trace form. |
| `atlas_rules` | atlas skill | The rules in force for a thing, with status, declaration and deciding scopes. |
| `atlas_concept` | atlas skill | What a query about one concept needs, in one result (section 14.1). |
| `atlas_query` | atlas skill | One select statement on the index tables and the view, the glossary tables and the tables of section 4.3 included, with no quoted text, with each value in `parameters` and named in the statement as `:name`. At most `query_rows` rows and `query_time`. |
| `atlas_schema` | atlas skill | The index tables and the view, the tables of section 4.3 included, with their comments. |
| `atlas_export` | atlas skill | Write the atlas as an Apache Atlas export archive to an absolute path outside every tracked source, or without a path beside the store (section 15.6), and the statements not exported beside it (section 15). Returns the file and counts. Runs a truncating checkpoint first (section 9.2) and changes no record. |
| `atlas_copy` | atlas skill | Write the whole store as one SQLite file at an absolute path outside every tracked source where no file is. Returns the file, its size and its count of claims (section 9.2). Changes no record. |
| `atlas_export_gaps` | atlas skill | The gap report of the export, paged (section 15.7), with the claims that this version does not recognize. Writes nothing. |
| `atlas_report` | atlas skill | Each conflict of the atlas, paged, the questions first (section 15.9). Each value shows its support. Writes nothing. |
| `atlas_build_report` | atlas skill | The report of the last build of a project, in parts (section 15.10). Records the build (section 9.4) and writes the export beside the store. |

1. Results are lines of text. A fact that several claims state is one line, with the support of each claim (section 15.2): its id, its state, its citation with the kind of the source and the quote, or the reporter and their words, or the method, the reason and the support of each claim that an inference rests on, the speaker of a transcript passage with its role and authority, and each verdict with who gave it and its method or reason. A state that a person's verdict decided names the person. An unverified state names its producer.
2. A citation gives the revision of a document only at its first use in a result.
3. The schema of findings and judgments reaches the agent through the tool definition. A prompt does not repeat it.
4. Agent SQL runs in `text()`. Each value is a `:name` bound parameter. A single quote is refused. A double-quoted word is only a name.
5. The atlas skill tells an agent not to use a stale claim as a fact.
6. A lookup gives its best answer and shows its sources. A single-valued field with more than one value in force shows the selected value first, then each other value in the order of the rule, each with its support. The single-value choice of section 15.4 orders most fields. The role and the authority of a person come in the order of section 8.4, the standing claim first. A list of data types shows the selected data type first, by the same rule. A lookup orders its lines before it cuts them, and never cuts the line of the selected value of a single-valued field. No conflict waits for the user.

### 14.1 Lookup by concept
1. `atlas_concept` takes a concept key. An unknown key gets the answer of the other lookup tools. A key of another kind is refused with a line that names `atlas_about`.
2. The result has these parts, in this order. Each part starts with a header line. A part with nothing to show is left out.
    1. `definition:` the declaration, the names, the descriptions, the abbreviations and the usages.
    2. `glossary:` each concept glossary statement, else the default glossary of the project of each declaration (section 4.2), then each concept category statement.
    3. `relations:` each concept relation that names the concept, both ways, one hop. A concept that is `narrower_than` it gets the count of assets that store it.
    4. `formula:` each formula, with its expression and input fields.
    5. `stored in:` each meaning, by match: exact, narrower, broader, related. A field shows its data type. A narrower match shows its restriction. At most `listed_assets` lines.
    6. `rules:` the required rules in force (section 13) of each dataset of a listed asset or a formula input, with the expression. Rules that hold are left out and counted in one line.
    7. `joins:` each relationship in force between two of those datasets, and each foreign key in force between two of them as a join (section 4.4). Direct only. A `one_to_many` join is printed from its right side as `many_to_one`. The claim is not changed.
    8. `not known:` no asset, no formula, and each gap of meaning on one of those datasets or its fields.
3. Each claim that is not rejected is shown, a stale claim with its state: the export lets it compete (section 15.4). The last line counts the rejected claims about the concept.
4. Parts 6 and 7 list at most `listed_facts` lines. A cut list says to select from `meaning` with `atlas_query` and the concept key in parameters.
5. One reader transaction.

#### 14.1.1 Judgments of the matcher
1. The matcher agent judges pairs of declared concepts from their definitions. `atlas_concept_matches` gives it the pairs. No step asks the user.
2. A judgment names two declared concepts, `subject` and `other`, an answer and a reason. The two concepts are two keys.
3. Each answer gives one concept relation:
    1. `same`: `same_as`, a merge (section 4.9).
    2. `narrower`: the subject `narrower_than` the other.
    3. `broader`: the other `narrower_than` the subject.
    4. `related`: `related_to`.
    5. `attribute`: the subject `attribute_of` the other. The subject is the property.
    6. `distinct`: `distinct_from`.
4. A relation of `same`, `related` or `distinct` goes from the concept with the smaller key to the other. So one pair gives one statement in either order.
5. The claim rests on one claim of each concept, its basis claim. The basis claim is the oldest concept declaration claim in force of the concept that gives a definition, by recorded time, then id. When none gives a definition, it is the oldest concept declaration claim in force. It is the claim whose definition `atlas_concept_matches` shows.
6. The evidence is an inference with the method `concept_match` and the reason of the judgment. The producer is the agent.
7. `atlas_submit_matches` checks each judgment, in the order of the input, and each check in this order. Each problem line starts with the position of its judgment. Checks 2 to 5 compare elements, not keys as written. The element of a key is the kept element of its group of merges (section 4.9). Inside one input, an earlier `same` judgment without a problem joins its two groups for the judgments after it.
    1. Each of the two keys, as written, has a concept declaration claim in force. Else: `<key> is not a declared concept`.
    2. The two keys have two elements. Else: `<subject> and <other> are one concept already`.
    3. No concept relation in force, of any kind, links a member of the group of one key with a member of the group of the other, either way. Else: `a relation links <subject> and <other> already: <claim ids>`.
    4. No earlier judgment of the same input names the same pair of elements. Else: `the pair <subject> and <other> repeats`.
    5. No claim that a person rejected states the relation of the judgment for the same pair of elements. Else, with the oldest such claim: `a person rejected <claim id>, which states this: give another answer or leave the pair out`. A person rejected a claim when it is rejected and the latest verdict among the verdicts of persons is a rejection. A verdict of an agent or a script is not read for this. The claim states the relation of the judgment when it is a concept relation of the relation of item 3 whose ends have the elements of the two keys. For `related_to`, `distinct_from` and `same_as` the order of the ends does not matter. For `narrower_than` and `attribute_of` it does. For `same`, a same-as statement of the pair in either direction counts too. The evidence of the rejected claim does not matter.
    6. Each of the two keys that has a concept declaration claim in force has a definition in force: the definition that `atlas_concept_matches` shows for the pair, from the oldest concept declaration in force that gives one. Else: `<key> has no definition, so the pair cannot be judged: leave the pair out`.
8. One problem refuses the whole input, and nothing is recorded. All problems come back in one pass.
9. The claims are stored as each inferred claim is, with their index rows, in one writer transaction. No infer task states them, so `inferred_in` does not hold them and no run withdraws them.
10. The state of the claim follows its basis (section 19.2, item 3). When a declaration of the pair leaves force, such as when its document is read again with another definition, the judgment leaves force with it and the pair is a candidate again.
11. A pair that a `distinct_from` relation in force links is no candidate of `atlas_concept_matches`, as a pair that any relation in force links.
12. A person rejects a judgment with a verdict through `atlas_record_verdicts`. A rejected judgment is out of force, so its pair is a candidate again. A rejection by a person stands, so a run does not state the relation again (item 7.5).
13. A rejected `same_as` judgment keeps the pair apart by the rule of section 4.9, item 8. `atlas_infer` states no merge of the pair by an exact rule (section 19.7, item 14).
14. The result counts the judgments by answer, in the order of the answers of item 3, and names each pair judged the same in its own line.
15. The matcher has one more answer, `unclear`: the definitions do not show how the two concepts relate. It gives no concept relation, and nothing is recorded for it. A pair whose definitions stay unclear after one call of `atlas_concept` is not `distinct`, because no source shows that the two are not one concept. The matcher leaves such a pair of two declared concepts out of `atlas_submit_matches`. A pair where one concept has no definition in force is such a pair, and `atlas_submit_matches` refuses its judgment (item 7.6). For a proposal it gives the answer `unclear` in its final message, and the atlas skill treats it as each other answer that is not `same`.

### 14.2 Search by meaning
1. The index is one vexicon space, `atlas-things`, one entry per declared thing. Cache of the database. Store `<data_dir>/atlas-search/`, apart from the vexicon tool group.
2. Entry id: hash of the key. Metadata: `key`, `kind`, `system`.
3. One pure function writes entry text from claims in force only: kind, name words, names, abbreviations, descriptions, definitions, usages, expressions, data type, owners, system kinds, stored concepts, and each open field value as its field name and its value. The kind of an open element is its kind name in words. The name of a glossary, a category or a classification in its declaration counts as a name. The description of a classification in its declaration counts as a description.
4. Port `ThingSearch`. The adapter runs the pinned vexicon with `uvx` as an MCP client. Tests use an in-memory adapter.
5. The adapter exists when the user settings allow vexicon and the server pins a release. The `atlas` tool group does not serve the `vexicon_` tools.
6. Stamp in space metadata: claim, verdict and reading counts, newest time.
7. After a build tool commits, the index replaces the entries of touched keys and the assets that store them. Stamp mismatch: rebuild whole.
8. While the ledger holds an open task (pending, claimed or judging), a build tool does not sync. It writes the paused stamp instead. A commit that ends the last open task starts one whole rebuild and does not wait for it.
9. Lookup with missing or other stamp: rebuild whole first. Lookup with the paused stamp: search the index as it is, and say in the last line that it is behind while a build runs.
10. A failure of the index never fails a build tool or a lookup. A wait past `search_time` ends the wait, not the work.
11. `atlas_find(text, kind)`: substring matches in key order, then meaning matches, concepts first. A substring match also searches abbreviations and the names of glossaries, categories and classifications. The kinds include `glossary`, `category` and `classification`, and each kind name of an open element. A `kind` is put in the form of section 4.6, item 8. A match on the kind name of an open element has the reason `kind <kind name>`. Queries: whole text and each word of 3+ letters. No key twice, at most `listed_matches`.
12. Each line is `key | reason`: `name`, `also named <name>`, `stores <concept> (<match>)`, or the first 80 characters of a description or definition.
13. Index missing, failed or slow: substring matches, then a note.

### 14.3 Question set
`atlas/evaluate.py` compares the substring search with `atlas_find`. In `catalog/server`:
1. `uv run python -m agent_skills_mcp.atlas.evaluate candidates` prints each claim in force with a known answer key, one JSON line.
2. Write questions as JSON Lines of `question`, `expected`, `kind`.
3. `uv run python -m agent_skills_mcp.atlas.evaluate score <questions.jsonl>` refuses a question that holds a word of its answer. Prints top-5 share per search, overall and per kind.

### 14.4 The atlas skill
1. One skill, `atlas`, is the entry for every ask about the atlas. Its description names plain asks: add, list, untrack, estimate, build, refresh, find concepts, questions about data and SQL.
2. `SKILL.md` maps the kind of ask to one action. `build.md` holds the build and `answer.md` the lookup. The agent reads a detail file only when the action needs it.
3. Adding only tracks (section 8.1). A build starts only on the owner's ask in the same turn. The agent calls `atlas_estimate` and says in plain words what the build reads, and does not wait for an answer.
4. A repo named without a path is looked up in the working directory and one level below. Several or no matches: the agent asks for the path.
5. A build starts with `atlas_read_tracked`. The meaning round runs only when a concept is declared.
6. Each worker takes one open batch and pulls its tasks until none is left. The orchestrator starts a worker for each next open batch when one finishes, so one worker at a time also finishes the build.
7. Finding concepts runs only on the owner's ask: `atlas_concept_candidates`, a proposal, a match, then `atlas_declare` of the new concepts as statements of the agent. The owner sees the list and can change or remove any concept.
8. Written text outside a repo is added with `atlas_track_documents`. A transcript is added with `atlas_track_transcript`: the agent passes, for each speaker label, the person, role and authority that the owner gives, and never infers an authority. An ask about what a build read or left out goes to `atlas_coverage`.
9. File summaries choose files only when the owner did not name them. Named files need no summaries: the steps that use summaries, the concept proposals and the search for connections, read the chosen files instead.
10. A database project, whose SQL files name no connection, gets the system of its repo when it is tracked (section 8.1, item 8).
11. The planner groups SQL files by the objects that each creates and uses, a creating file before and with the files that use its object.
12. A connection that reaches a source that is not tracked stays unmapped. Its statements get gaps with cause `unknown_connection`, and the build goes on. The report at the end of the build counts these statements and gives the open questions about connections. No step waits for the owner.
13. The extractor and the verifier submit for every claimed task. A unit is empty only when it states no fact about data. An empty unit gets a submission without findings, which ends the task. A statement that creates or alters a database object of a kind that the model does not know states a fact: the worker states the object as an open element.
14. A worker records each statement of a source, also one that another source, unit or speaker contradicts. The review and the states weigh them; a worker never leaves one out.
15. Before an open form, a worker uses the known statement: `index` for an index, `access` for a process that reads from or writes to a dataset, `derivation` for a target that a source populates, and `relationship` for datasets joined on fields.
16. When code computes a field that means a concept, a worker states the concept's formula with the expression as the code writes it, and a description of the concept, on the same lines, that says in words what the expression computes.
17. The verifier takes the system of a statement by the extractor's steps: the system of the repo holds for a statement that names no connection unless the unit shows another system. It rejects a person claim whose name is a heading and not the name of a person, such as the title of a list.
18. After the review, the build runs `atlas_infer`, matches the declared concepts (section 14.1.1), renders the datasets of each tracked system again, plans the infer tasks and runs reasoners on the mid model until no infer batch is open. Then it runs `atlas_infer` again until it states nothing new, as joins that reasoners state can complete others. No step of it waits for the owner. The verifier never reviews an inferred claim.
19. An answer names each inferred fact as inferred, with its method and the claims that it rests on.
20. A refusal does not stop a batch. After a refusal, the worker submits again: the refused findings, corrected, or an empty list when none is left. A refused finding that the worker cannot correct is submitted as a gap or in an open form. Then the worker claims the next task.
21. A process that a finding mentions and that the atlas does not hold is declared in the same submission, also when the unit shows no access and no derivation of it.
22. A relationship is stated only when the unit names both datasets and the paired fields. A name that hints at another table, such as an index or a column named after a foreign key, is not a relationship.
23. Each schema that the code creates is a namespace, also a schema that holds no object. The skill records it as a part in use of its source.
24. A repo without a README gets its description from what its files show: its folders, the kinds of its files and the files that its folder names point to. The description then cites the repo path and the files read. The skill asks the owner only when the files show nothing.
25. An ask to copy or back up the atlas goes to `atlas_copy`. An ask where the atlas is stored, or to keep it elsewhere, is answered with the user setting `atlas_store` (section 9.2).
26. A build runs to its report without a question. No step of adding a repo, summarizing its files, declaring concepts, mapping connections, building or extracting again waits for the owner.
27. The only step that waits for the owner's go is `atlas_reset`, because it deletes.
28. The owner never has to name a concept. After the file summaries, the agent proposes concepts, matches them with the declared concepts (section 14.1.1), and declares each proposal that the matcher did not judge the same as a declared concept.
29. A concept that the agent declares is a statement of the agent. Its origin is the path of the repo, its content the paths of at most five files that suggest it, and it has no definition. The readers take each definition from the sources.
30. The owner can add a concept, give a concept another name, merge two concepts or divide one at any time. Another name keeps the key, and the earlier names stay names of the concept. A merge is a same-as statement of the owner. A rejection of a merge by the owner keeps the two concepts apart. A divided concept is broader than each of its parts.
31. During a build the agent asks nothing. Each question goes into the report at the end of the build. The agent adds at most two questions about the setup, which the files do not show, to the setup questions of that report.
32. The report at the end of a build is the text of `atlas_build_report` (section 15.10), which the agent gives in one message, in plain words, in its order. The agent lists no claim. Nothing in the report waits for an answer.
33. A build ends with `atlas_build_report`, which exports as `atlas_export` does without a path, so each build leaves an archive beside the store (section 15.6).
34. With a run budget, the plan of one build holds only the documents that `atlas_map` lists above its budget line. The other documents wait for the next build, and the report says how many.
35. The order of a build is: read, survey, plan, extract, review, link and infer, report. The survey of a build calls `atlas_survey` for each tracked codebase. A codebase without a picture, or with files that no part covers, gets its picture there as item 36 says, and the build goes on. A setup question of the survey appears in the report of the build.
36. Adding a repo has a survey step, after the file summaries and before the concept proposals. The agent calls `atlas_survey`, then declares the picture as statements of the agent: the description of the codebase, and the parts with their prefixes and descriptions (section 4.11). Each tracked file belongs to a part. The agent makes the parts from the folders and the summaries. It opens a file only where the names and the summaries do not tell the role of a folder. Each description cites the paths that it rests on. The description of the codebase is the description of item 24.
37. The reply that ends the add step holds, in this order: the picture, short, with the description of the codebase, then one line for each part, at most ten part lines, with the count of parts left out and the tool that lists all; the setup questions of the survey; one question which concepts the owner wants the atlas to find in the source, with the held concepts that the survey found in the text. The agent still proposes concepts as item 28 says.
38. A later message of the owner can correct the picture, answer a question or name concepts. The agent records each correction and each answer as a statement of the person with the existing tools. A concept that the owner names goes through the steps of the concepts, which match it with the held concepts before a declaration.
39. The rule of dependency of the planner holds across parts: a file that creates or defines a thing comes before and with the files that use it. Where no dependency crosses parts, a batch holds the files of one part, and a part that holds shared logic comes before the parts that call it.
40. A call of the skill without an ask on an atlas that tracks nothing says in two sentences what the atlas does and asks for a source: the path of a repository, a folder of transcripts, or a document.

### 14.5 The survey
1. `atlas_survey` takes `project` and the key of a tracked codebase of the project. It is in the tool group of `atlas_map`. It writes nothing.
2. It runs when a repo is added, before any build, and in the survey step of a build. Its files are the chosen files of the repo, or, before a choice, the files that the listing of the repo gives. It takes the latest stored text of a file where the store holds it, and else reads the file from disk, as `atlas_estimate` does. It does the same for each other tracked codebase. A key that is not a tracked codebase of the project is refused. It reads the tracked repos and the summaries through a read-only connection to the store, as the store checks do, because the reader engine does not read their tables. It reads the claims and the stored texts in a transaction of the reader engine. It holds no write lock. It reads the files from disk after both reads.
3. The result is one text with six parts, in this order. Each part has a header line. A part with nothing to show says `none`.
    1. Folders: each folder that holds a file of the survey, with the count of files, the count of lines and the languages. The languages are the suffixes of the files, the most frequent first. A file without a suffix counts by its name. Then the stored one-line summaries of its files, at most ten for each folder, then one line with the count of summaries left out.
    2. Held datasets: each declared dataset that the text names, with the count of files that name it. A dataset counts only when a declaration claim in force declares it from another source: the claim cites no file of this codebase.
    3. Held concepts: each declared concept whose key name, written name, other name or abbreviation occurs in the text, with the count of files.
    4. Other codebases: each other tracked codebase of the project whose text names one or more of the held datasets that this text names, with the count of such datasets.
    5. Parts: each declared part of the codebase with its prefixes and its selected description, then the count of files of the survey that no part covers.
    6. Setup questions: the numbered questions on connections and on the product of a system that `atlas_build_report` gives (section 15.10, items 2.5 and 2.7). The same functions give them, so the two cannot differ.
4. A name names a file when its words follow each other in the text of the file, with one blank between two words. The words of a name and of a text are the words of the exact inference, and two words are equal as there (section 19.3 item 3): a name in singular form names a file that holds its plural form, and a name in camel case names a file that holds it with `_`. A name of fewer than three characters names nothing. The survey matches no name by meaning.
5. The names of a thing are the last name of its key, the names of its declarations, its name statements and its abbreviations.

## 15. Export to Apache Atlas
The export writes the atlas in the metadata model of Apache Atlas, release 2.5.0. It makes the atlas portable, and it shows what the atlas lacks.

1. The export changes no record. Its checkpoint (section 9.2) only moves the write-ahead log into the store file. The same atlas gives the same output, byte for byte.
2. The package holds the Atlas model files of the release unchanged, with their license and notice: the base model, the glossary model and the relational model. The export validates against them. It needs no Atlas server and no network.
3. Each kind of statement has an Atlas type. The lack of a type is never a reason to leave a statement out.
4. The export uses a standard Atlas type where one exists. Each custom type starts with `dataatlas_`. Custom types are in the type definition file of the archive and in this section.
5. The export never writes a guessed value to pass validation.

### 15.1 Mapping

| Model element | Atlas element |
|---|---|
| Glossary declaration | `AtlasGlossary`. The name is `name`. |
| Category declaration | `AtlasGlossaryCategory`. The name is `name`. `AtlasGlossaryCategoryAnchor` links it to its glossary. `AtlasGlossaryCategoryHierarchyLink` links the parent, end 1, to it, end 2. |
| Concept declaration | `AtlasGlossaryTerm`. The definition is `longDescription`. The name as written, when given, is `name`; else the name of the key. |
| Concept glossary | `AtlasGlossaryTermAnchor` from the glossary to the term. |
| Concept without a concept glossary in force | `AtlasGlossaryTermAnchor` from the default glossary of the project of its best declaration (section 4.2). |
| Default glossary of a project | `AtlasGlossary`, for each project, also when its declaration claim is rejected or absent. Without a declaration in the export, its name is the project id, and it carries no state. |
| Concept category | `AtlasGlossaryTermCategorization` from the category, end 1, to the term, end 2. It carries `status` and `description`. |
| Abbreviation | `abbreviation` of the term. |
| Usage | `usage` of the term. |
| System, codebase declaration | `dataatlas_system`, `dataatlas_codebase`. `part_of` is the relationship `dataatlas_system_parts`. A relational system is `rdbms_instance` (section 15.1.2). The name as written, when given, is `name`. The qualified name stays the key. |
| Namespace declaration | `dataatlas_namespace`, with `level`. The first namespace of a relational system is `rdbms_db`. |
| Dataset declaration | `dataatlas_dataset`, in its deepest declared namespace, else in its system. A dataset of a relational system is `rdbms_table`. |
| Field declaration | `dataatlas_field`, with `data_type`, `is_nullable` and `default_value`. A field of a relational system is `rdbms_column`, with `data_type`, `isNullable` and `default_value`. |
| System kind | `kind` and `product` of a `dataatlas_system`. Another kind is the custom attribute `kind`, and the attribute `kind` stays empty. A relational system takes the relational types instead, with the product as `rdbms_type` (section 15.1.2). |
| Owner | `owner`, an attribute of `Asset`, on the system, dataset or codebase. |
| Primary key | On a table, `isPrimaryKey` of its columns and the custom attribute `primary_key` of the table. Elsewhere, `dataatlas_primary_key`. |
| Foreign key | `rdbms_foreign_key` between two tables, else `dataatlas_foreign_key`. |
| Index | `rdbms_index` on a table, else `dataatlas_index`. |
| Classification declaration | A classification type definition (section 15.1.3). |
| Classification assignment | A classification on the entity of its target, with `propagate`. |
| Process declaration | `Process`, linked to its system or codebase by `dataatlas_process_home`. |
| Rule declaration | `dataatlas_rule`. The description is `description`; the expression is `expression`. The name as written, when given, is `name`. The qualified name stays the key. |
| Name | The `customAttributes` key `names` of the entity: a JSON array in sorted order. It holds each name statement, each written name of an exported declaration and each declared name of a merged element. The written name of a declaration that the single-value choice did not select is in it too, and its claim is in the list of statements not exported (section 15.5). It does not hold the name of the entity itself. An entity without another name has no key `names`. |
| Description | `description`. On a term, a glossary or a category, `shortDescription`. On a rule, `userDescription`. |
| Derivation | `dataatlas_derivation`, a subtype of `Process`, for a dataset or a field at either end. Its `inputs` is the source and its `outputs` the target. It has `transformation` and `expression`. Another transformation is the custom attribute `transformation`, and the attribute `transformation` stays empty. Its qualified name is `derivation:<target key><-<source key>`. |
| Derivation with a known process | As above. The qualified name ends with `@` and the process key. `dataatlas_derivation_process` links the process to it. The derivation adds no `inputs` or `outputs` to the process: access statements do that. |
| Derivation without a known process | As above, with the custom attribute `known_process` `false`. |
| Access to a dataset | `inputs` (read) or `outputs` (write) of the process. |
| Access to a field | `dataatlas_process_field_inputs` or `dataatlas_process_field_outputs`. |
| Meaning | `AtlasGlossarySemanticAssignment`. The match is its `description`. The restriction is its `expression`. It also carries `status`, `source` and `createdBy`. |
| Concept relation `synonym` | `AtlasGlossarySynonym`, ends in qualified name order. |
| Same as, and concept relation `same_as` | In force: not exported, with the reason `merged` (section 15.5). Each statement about the merged element maps onto the entity of the kept element. Out of force: `dataatlas_open_relation` with `kind` `same_as`, the merged element as subject and the kept element as other. |
| Concept relation `related_to` | `AtlasGlossaryRelatedTerm`, ends in qualified name order. |
| Concept relation `antonym` | `AtlasGlossaryAntonym`, ends in qualified name order. |
| Concept relation `preferred_term` | `AtlasGlossaryPreferredTerm`. The other concept is end 1, whose `preferredTerms` lists the subject. |
| Concept relation `replacement` | `AtlasGlossaryReplacementTerm`. The other concept is end 1, whose `replacedBy` lists the subject. |
| Concept relation `translation` | `AtlasGlossaryTranslation`. The subject is end 1, whose `translatedTerms` lists the other concept. |
| Concept relation `narrower_than` | `AtlasGlossaryIsARelationship`. The other concept is end 1, the generic term, whose `classifies` lists the subject. |
| Concept relation `valid_value` | `AtlasGlossaryValidValue`. The subject is end 1, whose `validValuesFor` lists the other concept. |
| Concept relation `attribute_of` | `dataatlas_term_attribute`. The other concept is end 1. |
| Concept relation `distinct_from` | `dataatlas_term_relation`, with `kind` `distinct_from`, as a relation of another kind. |
| Concept relation of another kind | `dataatlas_term_relation`, with `kind` the kind as written. The subject is end 1, whose `relatesTo` lists the other concept. The kind is part of the identifier of the relationship, so two kinds between two terms are two relationships. |
| Relationship | `dataatlas_join`, with `cardinality`. `dataatlas_join_left` and `dataatlas_join_right` link it to each field of a side once, with `positions`: the places of the field in that side, from 1, in ascending order. A field can be at several places of one side. |
| Rule scope | `dataatlas_rule_scope`, with `status` and `having_field`, linked by `dataatlas_rule_scopes` and `dataatlas_rule_scope_target`. |
| Formula | `dataatlas_formula`, with `expression`, linked by `dataatlas_formula_term`, by `dataatlas_formula_inputs` to each field input and by `dataatlas_formula_parameters` to each open element input. |
| Gap | `dataatlas_gap`, with `missing` and `cause`, linked to the entity of its subject by `dataatlas_gap_subject`, or by `dataatlas_gap_glossary_subject` when the subject is a glossary, a category or a term. A gap on a classification has no link: a classification has no entity. Another cause is the custom attribute `cause`, and the attribute `cause` stays empty. |
| Open element declaration | `dataatlas_open_element`, with `kind` the kind name and `name` the name as written. Every kind name shares this one type. The home is the owner of the open element: `dataatlas_open_element_home` links the entity of the home, end 1, to it, end 2. The home can be an open element. A home that is not in the export gives no link. An open element whose chain of selected homes returns to it gets no link. The claims of the export do not change for it. The gap report names the chain (section 15.7). |
| Open field value | `dataatlas_open_field_value`, qualified name `open_field:<element key>#<field name>`, with `element_key`, `field_name` and `value`. `dataatlas_open_field_value_element` links it to the entity of its thing. |
| Open relation | `dataatlas_open_relation`, qualified name `open_relation:<subject key>#<kind name>@<other key>`, with `kind`, `subject_key`, `other_key` and the optional `description`. `dataatlas_open_relation_subject` and `dataatlas_open_relation_other` link it to the entity of each end. |
| Claim | `dataatlas_evidence`, qualified name the claim id, linked to each entity that the claim supports: a term by `dataatlas_evidence_supports_term`, a glossary by `dataatlas_evidence_supports_glossary`, a category by `dataatlas_evidence_supports_category`, any other entity by `dataatlas_evidence_supports`. |
| Document of a passage | `dataatlas_source`, qualified name `source:<document>`, with `kind`, linked to each evidence by `dataatlas_source_evidence`. Its `kind` is the stored kind of the revision that the first exported claim of the document, in claim id order, cites (section 8.2). |

1. The qualified name of a thing is its key. A statement entity takes a qualified name from its statement: `join:`, `rule_scope:`, `formula:`, `gap:` and `derivation:`. A join and a formula end with a digest of the statement.
2. Each glossary relation between two terms carries `status`, `source` and `description`. A term categorization carries `status` and `description`: its type has no `source`. An anchor and a category hierarchy link carry nothing. `source` is the citation of the claim: `<document>@<revision>#L<first>-L<last>`, or `report of <origin>`. The `description` of a term relation is the quote.
3. Each entity that a claim states carries `state` in its `customAttributes`. It comes from its best declaration, by the single-value choice with the source order for structure. A statement entity and an evidence entity take it from their own claims. A source carries none: no statement states it. A default glossary without a declaration in the export carries none. No custom attribute and no relationship attribute has the key `confidence` or `verification`.
4. A producer is written by role: `script <name>`, `agent <name>` or `person`. A person's name is never written.
5. A system whose `part_of` system is not in the export gets no `dataatlas_system_parts`. The claim is still exported.
6. The export resolves merges by the rule of the lookups (section 4.9). It chooses the kept element of each group from the claims in force, so the lookups and the export keep one element.
    1. A same-as statement in force that joined and each declaration that is not rejected of a merged element are not exported, with the reason `merged`. No other claim has that reason.
    2. A same-as statement in force that names an element that is not declared is not exported, with the reason `container not in force`. Its entry names that element in `missing`.
    3. A same-as statement in force that joins nothing for another cause is not exported, with the reason `conflict` and the cause `merge without effect` (section 15.5).
    4. Each other statement about a merged element maps onto the entity of the kept element. A statement that gives a single-valued field of the merged element competes for that field of the kept element: the single-value choice runs over the group.
    5. Each qualified name and each link resolves its keys through the merges: the entity of a thing, an open field value, a rule scope, a primary key and its column marks, a foreign key, an index, a gap, a formula, a join side, an open relation and the process of a derivation. So two claims that give one fact after a merge give one entity, and each of the two is exported as its support.
    6. A thing inside a merged element keeps its key. Its container is the entity of the kept element. Its container chain goes on from the kept element. A primary key of a merged table marks the columns of the kept table, its own among them.
    7. The name of each merged element is a name of the kept element in the custom attribute `names`.
    8. A same-as statement that is stale is exported as an open relation of the kind `same_as`. Atlas has two roots of entity types, so no one relationship type joins a term to an open element. An entity joins any two.
    9. A classification has no entity of its own to merge. So the rule of merges joins no classification, in the lookups and in the export alike (section 4.9, item 4).
7. End 1 of a relationship holds the attribute that the end 1 definition names, and its values are the end 2 entities. The ends of each glossary relation type follow the glossary model file of the release. The validation checks them.
8. Each term has exactly one `AtlasGlossaryTermAnchor`, and each category exactly one `AtlasGlossaryCategoryAnchor`. A concept glossary statement that names a glossary that is not in the export is not exported, with the reason `container not in force`, and the term takes the default glossary.
9. A category declaration whose parent chain returns to its own category is not exported, with the reason `conflict`. The chain follows the parents of every category declaration that is not rejected. A category without another declaration is then not in the export, and the statements that need it follow the rule for a thing that is not in the export.
10. An open field value and an open relation are entities, not custom attributes or relationships. So no limit of Atlas on a custom attribute applies to a field name or a value, and Atlas, which reuses one relationship of a type between two entities, keeps two kinds between one pair of things and a relation of a thing to itself.
11. An open field value or an open relation whose thing is a classification has no link to it: a classification has no entity. The key attribute still names it.

#### 15.1.1 Custom types

| Type | Supertype | Attributes |
|---|---|---|
| `dataatlas_system` | `Infrastructure` | `kind` (a known kind) |
| `dataatlas_codebase` | `Infrastructure` | none |
| `dataatlas_namespace` | `Infrastructure` | `level` |
| `dataatlas_dataset` | `DataSet` | none |
| `dataatlas_field` | `DataSet` | `data_type`, `is_nullable`, `default_value` |
| `dataatlas_derivation` | `Process` | `transformation` (a known transformation), `expression` |
| `dataatlas_join` | `Referenceable` | `cardinality` (required) |
| `dataatlas_formula` | `Referenceable` | `expression` (required) |
| `dataatlas_rule` | `Asset` | `expression` |
| `dataatlas_rule_scope` | `Referenceable` | `status` (required), `having_field` |
| `dataatlas_gap` | `Referenceable` | `missing` (required), `cause` (a known cause) |
| `dataatlas_source` | `Asset` | `kind` (required) |
| `dataatlas_person` | `Asset` | `role`, `authority`; `name` from the declaration, `qualifiedName` the person key |
| `dataatlas_evidence` | `Referenceable` | `statement` (JSON), `evidence_kind` (`passage`, `report` or `inference`), `producer`, `recorded` (required); `revision`, `first_line`, `last_line`, `quote`, `origin`, `content`; for an inference `method`, `reason` and `rests_on`, the list of the ids of the claims that it rests on. Its type version is 1.1. |
| `dataatlas_primary_key` | `Referenceable` | none |
| `dataatlas_foreign_key` | `Referenceable` | `constraint_name` |
| `dataatlas_index` | `Asset` | `is_unique` (required) |
| `dataatlas_open_element` | `Asset` | `kind` (required) |
| `dataatlas_open_field_value` | `Referenceable` | `element_key`, `field_name`, `value` (required; `value` not indexed) |
| `dataatlas_open_relation` | `Referenceable` | `kind`, `subject_key`, `other_key` (required); `description` (not indexed) |

1. The custom enums are `dataatlas_transformation`, `dataatlas_cardinality`, `dataatlas_rule_status`, `dataatlas_missing`, `dataatlas_cause` and `dataatlas_system_kind`. Their members are the members of the closed lists and the known names of the open lists of the model. An enum attribute of an open list is optional: another name is a custom attribute of the same key (section 4.6).
2. The custom relationship types: `dataatlas_system_parts`, `dataatlas_system_namespaces`, `dataatlas_namespace_namespaces`, `dataatlas_system_datasets`, `dataatlas_namespace_datasets`, `dataatlas_dataset_fields`, `dataatlas_process_home`, `dataatlas_derivation_process`, `dataatlas_process_field_inputs`, `dataatlas_process_field_outputs`, `dataatlas_term_attribute`, `dataatlas_term_relation`, `dataatlas_join_left`, `dataatlas_join_right`, `dataatlas_formula_term`, `dataatlas_formula_inputs`, `dataatlas_rule_scopes`, `dataatlas_rule_scope_target`, `dataatlas_gap_subject`, `dataatlas_gap_glossary_subject`, `dataatlas_source_evidence`, `dataatlas_evidence_supports`, `dataatlas_evidence_supports_term`, `dataatlas_evidence_supports_glossary`, `dataatlas_evidence_supports_category`, `dataatlas_instance_tables`, `dataatlas_database_namespaces`, `dataatlas_dataset_primary_key`, `dataatlas_primary_key_fields`, `dataatlas_dataset_foreign_keys`, `dataatlas_foreign_key_fields`, `dataatlas_foreign_key_references`, `dataatlas_foreign_key_referenced_fields`, `dataatlas_dataset_indexes`, `dataatlas_index_fields`, `dataatlas_evidence_speakers`, `dataatlas_open_element_home`, `dataatlas_formula_parameters` and the six open link types of item 10.
7. `dataatlas_evidence_speakers` links the evidence entity of a claim with a transcript passage to the speaker of the claim, when the person is in the export.
3. The glossary types are not `Referenceable`. Each has its own evidence relation, so that evidence can support it.
4. `dataatlas_term_attribute` has the attributes of a standard glossary relation. `dataatlas_term_relation` has them too, and `kind`, a required string.
5. `dataatlas_join_left`, `dataatlas_join_right`, `dataatlas_primary_key_fields`, `dataatlas_foreign_key_fields`, `dataatlas_foreign_key_referenced_fields` and `dataatlas_index_fields` have `positions`, an `array<int>`, required.
6. The service type of each custom type is `data_atlas`. Its version is `1.0` when it was added. Each change of a type raises its version.
7. An end that a system, a dataset or a field can take accepts the relational types too. `dataatlas_system_parts` has `Asset` at both ends. `dataatlas_process_home` has `Asset` at end 1. `dataatlas_open_element_home` has `Asset` at end 1, so a system, a namespace, a dataset, a process and an open element can each be the home. The field ends of `dataatlas_process_field_inputs`, `dataatlas_process_field_outputs`, `dataatlas_join_left`, `dataatlas_join_right` and `dataatlas_formula_inputs` are `DataSet`.
8. The dataset and field ends of a custom key or index relationship are `DataSet`. A custom foreign key can so refer to a table, as a foreign key of a file store to a relational table does.
9. `dataatlas_system`, `dataatlas_derivation` and `dataatlas_gap` have the version `1.1`: their enum attribute of an open list became optional. `dataatlas_field` has the version `1.1`: it gained `is_nullable` and `default_value`. `dataatlas_gap` has the version `1.2`: its subject became an element of any kind. `dataatlas_open_element_home` has the version `1.1`: its description names the open element as a home. Its ends did not change.
10. Atlas has two roots of entity types: the glossary types descend from `__internal`, every other type from `Referenceable`. So each link from an open statement entity to a thing has two types: `dataatlas_open_field_value_element` and `dataatlas_open_field_value_glossary_element`, `dataatlas_open_relation_subject` and `dataatlas_open_relation_glossary_subject`, `dataatlas_open_relation_other` and `dataatlas_open_relation_glossary_other`. A thing that is a glossary, a category or a term takes the glossary type.
11. End 1 of each open link type is the open statement entity, of cardinality single. End 2 is the thing, of cardinality set: `openFieldValues`, `openRelations` or `openRelatedFrom`.
12. The value of an open field value and the description of an open relation are not indexed, so that no index puts a length limit on them.

#### 15.1.2 Relational systems
1. The single-value choice among the kind claims of a system that are not rejected selects its kind (section 15.4). A stale claim comes after each claim in force by the state step. A system is relational when the selected kind is `relational_database`.
2. A relational system is `rdbms_instance`. Its first namespace level is `rdbms_db`, linked to it by `rdbms_instance_databases`. Each dataset is `rdbms_table`. Each field is `rdbms_column`, linked to its table by `rdbms_table_columns`.
3. A table whose first namespace is in the export is in that database, by `rdbms_db_tables`.
4. A table without a namespace in the export is a table without a database. `dataatlas_instance_tables` links the instance to it. The relational model has no relationship for this.
5. A namespace below the database keeps the type `dataatlas_namespace`. `dataatlas_database_namespaces` links the database to a namespace of the second level. `dataatlas_namespace_namespaces` links deeper namespaces, as in any system. A table is in its database, never in a deeper namespace.
6. `name_path` of a table is the names of its path after its database, each escaped as in a key, joined by `/`. The table's own name is the last name. A table without a database has every name of its path.
7. `rdbms_db` has no attribute for the level of a namespace. The level is its custom attribute `level`.
8. Each kind claim with another kind than the selected one is in conflict (section 15.4). A system without a kind claim, and a system whose selected kind is not `relational_database`, keep the custom types. Such a system has its kind in `kind` and its product in `product` of `dataatlas_system`.
9. The product of a relational system is `rdbms_type` of the instance. The kind of a relational system is the custom attribute `kind` of the instance, because `rdbms_instance` has no attribute for it.
10. A primary key of a table sets `isPrimaryKey` true on its columns and false on each other column of the table in the export. A column of a table without a primary key has no `isPrimaryKey`.
11. The table keeps the names of its primary key fields, in order, in the custom attribute `primary_key`, a JSON array. This is the single-valued field that two primary keys of one table compare.
12. The export holds one foreign key for each pair of field lists. The single-value choice among the claims of that pair selects its constraint name. A claim without a name agrees with a claim with a name.
13. A foreign key between two tables with a selected constraint name is `rdbms_foreign_key`. `rdbms_table_foreign_key`, `rdbms_foreign_key_key_columns`, `rdbms_foreign_key_table_references` and `rdbms_foreign_key_column_references` link it. Its constraint name is `name`, which the relational model requires.
14. A foreign key between two tables without a selected constraint name is `dataatlas_foreign_key`. So is a foreign key with one end outside a relational system. Its constraint name is `constraint_name`. The foreign key never leaves the export for want of a name.
15. An index of a table is `rdbms_index` with `isUnique`. `rdbms_table_indexes` and `rdbms_index_columns` link it. An index of any other dataset is `dataatlas_index` with `is_unique`.
16. The relationships of the relational model hold no order. A relational foreign key keeps the names of its fields in order in the custom attributes `fields` and `referenced_fields`. A relational index keeps them in `fields`. Each is a JSON array.
17. A custom primary key, foreign key or index links each field once, with `positions`, the place of the field in its list, from 1.
18. A custom primary key has the qualified name `primary_key:<dataset key>`. A foreign key has `foreign_key:<dataset key>#<digest of both field lists>`. An index has `index:<dataset key>#<index name>`.
19. `rdbms_type` of an instance is required. A relational system without a product keeps the relational types, and the validation reports `rdbms_type` as missing (section 15.7). The export does not guess a product.

#### 15.1.3 Classifications
1. Each classification declaration in the export is a classification type definition in the type definition file.
2. Its type name is `dataatlas_classification_` and the bare name of the classification. Each `-` is written as `_`. Each character other than an ASCII letter or digit is written as `.`, its code point in hexadecimal, and `.`.
3. Atlas permits a letter, then letters, digits, `_`, ` ` and `.` in a classification type name. A bare name has no `_`, and `.` appears only around a code point, so two classifications never share a type name.
4. Its description is the description of the declaration. Its `options` hold the declared name under `name`. Its entity types are `Asset` and `AtlasGlossaryTerm`. Its service type is `data_atlas`, and its version `1.0`.
5. The name and the description are single-valued fields with the source order for meaning.
6. A classification declaration states no entity. Its evidence entity supports no entity.
7. A classification assignment in the export is a classification on the entity of its target, with `propagate`. An entity holds each classification once, in type name order.

### 15.2 Support
The atlas gives no score and no level to a claim. The answer to the question "why does the atlas say this" is the support of the claim.

1. The support lists the evidence of the claim. A passage shows the source, the kind of the cited revision, the revision, the lines and the quote. A passage of a transcript also shows the speaker of the claim, with the name, the role and the authority of the standing of the person (section 8.4). A person without an authority claim in force shows the authority `unknown`. A report shows who reported it and their words. An inference shows its method, its reason, and the support of each claim that it rests on, with its state; a claim that the read did not reach shows only its id (section 19.1).
2. The support lists each verdict on the claim, in the order the atlas recorded them: who gave it, what it decided, and its method or its reason.
3. The support shows the state of the claim.
4. One pure function builds the support from stored values: the claim, its state, its verdicts, the kinds of the document revisions, the speakers of the claims and the standing of each person.
5. Each lookup that shows a fact shows the support of each claim that states it (section 14, item 1).
6. In the export, each evidence entity and each source entity is related to the entity that it supports (section 15.1). The export writes the support, not a measure of it.
7. The Atlas attribute `confidence` of a term assignment stays empty. The atlas has no measured value for it, and a guessed value would state a precision that no source gives.

### 15.3 States in the export

| State | Status of a term relation or a term assignment | Exported |
|---|---|---|
| upheld | `ACTIVE` | Yes |
| unverified | `DRAFT` | Yes |
| contested | `DRAFT` | Yes |
| stale | `OBSOLETE` | Yes |
| rejected | none | No |

An Atlas entity has no such status. An entity that a claim states carries `state` in its `customAttributes` (section 15.1, item 3).

### 15.4 One value for a single-valued field
1. A single-valued field with more than one claim that is not rejected gets one value. Every claim that is not rejected competes, in a lookup and in the export. A stale claim comes after each claim in force by the state step. The single-value choice selects, in this order:
    1. A claim that a person stated or upheld. A person stated a claim when a person produced it, or when its evidence is a report with origin `user`. A person upheld a claim when the latest verdict of a person upholds it. A stale claim does not pass this step: the text that the person stated or upheld has changed.
    2. The decision: of two claims that pass the person step, the claim that the person decided later comes first. The time of the decision is the recorded time of the claim when a person stated it, and the recorded time of the latest verdict of a person that upholds it. When both exist, the later of the two counts. A claim that does not pass the person step has no decision, so this step never decides between two such claims.
    3. The state, in the order `upheld`, `unverified`, `contested`, `stale`.
    4. The source order of the field.
    5. The authority of the speaker, in the order `authoritative`, `informed`, `unknown`.
    6. The earliest recorded time.
    7. The smallest claim id.
2. The choice is a rule of precedence. It is not a score and not a measure of how likely a claim is correct.
3. Evidence that is not a transcript passage, and a transcript passage without a speaker, count as authority `unknown`. A passage with a speaker has the standing authority of its speaker (section 8.4).
4. Each other claim with another value is not exported, with the reason conflict. Its entry names the claim that gave the value and the step that decided between the two: the first step at which they differ. A claim with the same value is exported. Text values are the same when they differ only in whitespace. Other values are the same when they are equal.
5. A field that the selected claim leaves empty takes the value of the next claim in agreement that gives one.
6. There are two source orders. Each is a rule of precedence, not a measure of how likely a source is correct:
    1. For structure: `catalog`, `code`, `document`, `transcript`. A catalog records what exists.
    2. For meaning: `document`, `transcript`, `catalog`, `code`. A document records what people mean.
7. A report comes before every kind in both orders. A kind that an order does not name comes after each kind that it names: a rendering, and a kind that the code does not know. Kinds that an order does not name are equal. An inference comes after every source kind, in both orders, a kind that an order does not name included. So a written value comes before an inferred one, unless a person upheld the inferred one.
8. The kind of a passage is the stored kind of the document revision that it cites (section 8.2). The key of a document is its name and its revision, and each revision has its own kind.
9. A declaration that gives its field no value does not compete for it: a system declaration without the system it is part of, a namespace declaration without a level, a field declaration without a data type, a nullability and a default value, a concept declaration without a definition and a name. A declaration that gives no single-valued field a value has no slot in the export, so it never stops an export. The name as written of a system, a codebase or a rule is a single-valued field of its own, apart from the other fields of its declaration. It has the source order of the other fields: structure for a system and a codebase, meaning for a rule. The name and the definition of a concept are two single-valued fields: a concept declaration competes only for the one it gives a value, and a claim that loses one field stays in the export while its other value is selected or agrees. A lookup shows the name and the definition of each concept declaration on two lines, each in the order of its own field, and says `no definition` when no declaration gives one.
10. One pure function orders the claims of a single-valued field, the claim of the selected value first: by the single-value choice, or for the role and the authority of a person by the order of section 8.4. A lookup and the export both use it with the same claims, so they give the same answer.
9. The single-valued fields and their source order:

| Field | Statement | Source order |
|---|---|---|
| `partOf` of a system | System declaration | structure |
| `level` of a namespace | Namespace declaration | structure |
| `data_type`, `isNullable` or `is_nullable`, `default_value` of a field | Field declaration | structure |
| `transformation`, `expression` of a derivation | Derivation | structure |
| `cardinality` of a join | Relationship | structure |
| `longDescription` of a term | Concept declaration | meaning |
| `name` of a term | Concept declaration | meaning |
| `name` of a glossary | Glossary declaration | meaning |
| `name`, `parentCategory` of a category | Category declaration | meaning |
| `anchor` of a term | Concept glossary | meaning |
| `abbreviation` of a term | Abbreviation | meaning |
| `usage` of a term | Usage | meaning |
| `description`, `expression` of a rule | Rule declaration | meaning |
| `description`, `shortDescription`, `userDescription` | Description | meaning |
| `description`, `expression` of a term assignment | Meaning | meaning |
| `status` of a rule scope | Rule scope | meaning |
| `kind` and `product` of a system | System kind | structure |
| `owner` of a system, dataset or codebase | Owner | structure |
| `primary_key` of a table, the fields of a custom primary key | Primary key | structure |
| `name` or `constraint_name` of a foreign key | Foreign key | structure |
| `isUnique` or `is_unique`, and the fields of an index | Index | structure |
| `name`, `description` of a classification type | Classification declaration | meaning |
| `propagate` of a classification on an entity | Classification assignment | meaning |
| `name` of an open element | Open element declaration | meaning |
| `home` of an open element | Open element declaration | meaning |
| `value` of an open field value | Open field value | meaning |
| `description` of an open relation | Open relation | meaning |
| `state` of an entity | Its declarations | structure |
| `status`, `source` of a glossary relation | Its claims | meaning |

### 15.5 Statements not exported
1. Each claim is in the export or in the list of statements not exported, never in both.
2. The list gives one reason for each claim:
    1. `rejected`: the claim is rejected.
    2. `conflict`: another claim gave the single-valued field another value (section 15.4), a concept category places the term in a category of another glossary than the glossary of the term in the export, or a category declaration closes a parent cycle (section 15.1, item 9). The entry says what decided it, as a closed list of causes:
        1. `single-value choice`: the selected claim and the step of section 15.4 that decided. The written name of a declaration that the single-value choice did not select is in `names` of its element (section 15.1), and its claim is in this list.
        2. `standing`: the selected claim, the standing role or authority claim of the person (section 8.4).
        3. `parent cycle`: no claim is selected.
        4. `other glossary`: the glossary of the term. The anchor of a term may come from the default glossary without a claim, so the entry names the glossary and not a claim.
        5. `merge without effect`: a same-as statement in force joins nothing. The field `why` says why: `two_known_kinds`, `known_word_of_another_kind`, `rejected_merge` or `classifications` (section 4.9, item 7).
    3. `merged`: a same-as statement in force that joined, or a declaration of a merged element (section 15.1, item 6).
    4. `container not in force`: the claim mentions a thing that is not in the export. The entry names each such thing in `missing`. A thing is in the export when a declaration of it is not rejected and each container of its container chain has such a declaration. A default glossary is always in the export. A category declaration that closes a parent cycle declares nothing.
    5. `unrecognized`: this version does not recognize the claim (section 5.1).
    6. `part of a codebase`: the claim declares or mentions a part of a codebase (section 4.11). Apache Atlas has no type for it.
3. The list is a file beside the archive, at the archive's path with `.not-exported.jsonl` added. Each line is a JSON object with `claim`, `kind` and `reason`, in claim id order. A conflict also has `cause`, and `selected` and `step`, `selected`, `glossary`, or `why`, as its cause gives them. An unrecognized claim also has `record`, its stored record as written. A claim whose container is not in force also has `missing`, the keys of the things that the export lacks.

### 15.6 Archive and determinism
1. The archive has the layout of an Atlas export archive: `atlas-export-info.json`, `atlas-export-order.json`, `atlas-typesdef.json`, and one `<guid>.json` per entity.
2. The type definition file holds the custom types and the classification types only. The standard types are in every Atlas server.
3. The identifier of an entity is a version 5 UUID of its type and its qualified name, in one fixed namespace. The identifier of a relationship is a version 5 UUID of its type and the qualified names of both ends.
4. The entity order puts containers and the ends of relationships first: glossaries, categories, terms, systems, codebases and instances, namespaces and databases, datasets and tables, fields and columns, rules, processes, statement entities, keys and indexes, sources, evidence. Within one tier the order is by qualified name. Statement entities, keys and indexes share one tier.
5. Each relationship is written once, in the relationship attributes of the end that comes later in the entity order.
6. The export info holds the Atlas release, the counts of entities by type, and the time of the latest claim, verdict or reading in the atlas. It never holds the time of the export. Its status is always `SUCCESS`.
7. Each archive entry has the fixed time 1980-01-01 00:00:00. The entries are in sorted order. JSON keys are sorted.
8. Each entry is stored without compression. Deflated bytes differ between builds of zlib, so a compressed archive of one atlas could differ between machines.
9. The mapper writes a relationship only between entities of the export. The archive refuses a relationship whose end is not an entity of the export.
10. Without a path, the archive goes in the folder of the store file, with the name `<project id>-atlas-export.zip`. Without a project id, the name is `atlas-export.zip`.

### 15.7 Validation and the gap report
1. The validation checks each entity and relationship against the standard and custom type definitions:
    1. The type exists.
    2. Each attribute exists on the type or a supertype.
    3. Each required attribute has a value.
    4. Each value fits its type: primitive, enum, array or map. The type name of each attribute is parsed once, with the type definitions. A struct or an entity reference is not checked.
    5. Each qualified name and each identifier occurs once.
    6. Each end of a relationship is an entity of the export of the type that the end requires.
    7. An end of cardinality one holds at most one relationship of its type.
    8. An array holds at most the maximum count of values of its attribute.
    9. The limits of Atlas on custom attributes: a key of at most 50 characters of the permitted characters, a value of at most 500 UTF-16 code units. A character outside the basic plane counts as 2 units.
    10. Each classification type of an entity exists. Its entity types are empty, or they hold the type of the entity or a supertype of it.
    11. The archive is written when validation fails. The gap report lists the failures.
2. The gap report lists, in parts:
    1. Each validation failure, with the element and the attribute.
    2. Each missing required field.
    3. For each recommended field, the count of elements that lack it. A field that an entity holds as a custom attribute, such as another kind of a system, is not lacking.
    4. The datasets, fields, tables and columns without a term, and the terms without a dataset or field.
    5. The tables of relational systems without a primary key.
    6. The gap statements in force.
    7. The parts of tracked sources that their latest read did not read, each with its source, its status and its reason (section 8.5).
    8. The claims that this version does not recognize, each with its id, its kind and its stored record (section 5.1).
    9. The open names, where the known model has no type: each open element kind name, open relation kind and open field name, with its count of claims in force (section 4.7).
    10. The cycles of derivations: each group of things that the derivations in force lead from each one to each other one, once, with the keys of its things in order (section 19.6).
    11. The chains of homes that return to their start: each group of open elements whose selected homes lead from each one to each other one, once, with the keys of its elements in order. It has its own header. One function finds the groups of this part and of the cycles of derivations (section 4.7, item 32).
    12. The cycles of merges: each group of elements that the same-as statements that joined lead from merged to kept, from each one to each other one, once, with the keys of its elements in order. A same-as statement that joins nothing is no part of a cycle. The later merge of a person selects one direction (section 4.9, item 14).
3. The recommended fields:

| Type | Fields |
|---|---|
| System | `kind`, `product`, `owner` |
| Codebase, instance | `owner` |
| Namespace | `level` |
| Database | none |
| Dataset, table | `description`, `owner` |
| Field, column | `data_type`, `description` |
| Primary key, foreign key, index | none |
| Term | `shortDescription`, `longDescription`, `abbreviation`, `usage` |
| Glossary | `shortDescription` |
| Category | none |
| Rule | `expression` |
| Derivation | `expression` |
| Open element, open field value, open relation | none |

### 15.8 Concerns of the export
1. The export was not imported into a running Atlas server. Its shapes follow the Java sources of the release.
2. A source often does not give the product of a relational system. The catalog import takes it only from the system row. The export of a relational system without a product lacks `rdbms_type`.
3. The qualified name of a term is its key in the atlas. The Atlas glossary service gives a term the form `name@glossary` when it creates one, so an import can rename the term. This is not tested.

### 15.9 Report of conflicts
1. `atlas_report` lists each conflict of the atlas, paged. It writes nothing.
2. A conflict is a single-valued field with two or more different values among the claims that are not rejected. The report reads these claims as the lookups and the export read them: each statement as it reads for the kept elements of its merges (section 4.9). Values are different when the lines that show them differ.
3. The selected value of a conflict is the value that the order of its field selects (section 15.4). The export writes it, and the lookups show it first. Each other value names the step of the single-value choice that decided against it, or `latest` for the role and the authority of a person.
4. A conflict is a wording conflict or a fact conflict. The class is a property of the field, and the report never reads the text of a value to find it.
    1. A wording conflict is a conflict of a field that holds text that describes an element in the words of a source: the description of a thing, the definition of a concept, the usage of a concept and the description of an open relation.
    2. Each other conflict is a fact conflict.
5. A fact conflict is a question when no person stated or upheld the claim of the selected value, by the person step of section 15.4. A wording conflict is never a question. The class changes neither the selected value, nor a lookup, nor the export.
6. The first line counts, in this order: the questions, the descriptions with more than one wording that no person decided, the conflicts that a person decided, and the other entries. A report without any of them is one line that says so.
7. The report has four parts, in this order. A part with nothing to show is left out.
    1. The questions. The line of a question says how to decide it: uphold the claim of a value with `atlas_record_verdicts`, or state the value with `atlas_declare`.
    2. The conflicts that a person decided, fact and wording, with the values that sources state against the decision.
    3. The descriptions with more than one wording that no person decided. The header says that the atlas shows and exports the selected wording, that no decision is necessary, and that the user chooses another wording by upholding its claim with `atlas_record_verdicts`.
    4. The other entries: each conflict entry of the list of statements not exported (section 15.5) whose claim no value of a conflict of the report holds, in the order of that list, with the words of its cause. So each conflict entry of the export is part of the report.
8. In the first three parts, the conflict of the element that more claims mention comes first. A claim mentions an element when its statement names the element as a thing that must be declared first, and counts once for each element. With equal counts, the conflict with the smaller field comes first.
9. Each value shows the support of each of its claims (section 14, item 1). Each conflict cites its documents on its own lines, so each conflict gives the revision of a document at its first citation.
10. A run does not wait for an answer to a question.

### 15.10 Report of a build
1. `atlas_build_report` gives the report of the last build of a project as one text. It records the build first (section 9.4).
2. The report has eight parts, in this order. Each part has a header line. A part with nothing to say is left out.
    1. What the build did: the text of `atlas_progress`, with its task counts, its failed tasks with their last problem, its line that offers a retry, and its claim counts by state. Then one line for the window: the claims of the project recorded in it, and the claims of the project recorded before it that are stale or rejected now.
    2. What was not read: the counts of `atlas_coverage`, then each part skipped or failed with its reason. Each tracked system whose rows file is missing, with the path. The count of documents that wait for a plan, as `atlas_map` lists them, and the budget line of `atlas_map` when a budget is set.
    3. Concepts: the count and the keys of the concepts new in the build. Each pair of concepts that the matcher judged the same in the window, from a claim that is not rejected. The terms that the gap report lists as terms without a dataset or field, with the sentence that the user can merge one into another concept or give it a definition.
    4. Conflicts: the count line of `atlas_report`, then its first questions with the selected value of each, in its order, then the sentence that `atlas_report` lists all of them.
    5. Statements without a system: the count of gap statements in force with the cause `unknown_connection`, and of their subjects, with the sentence that the atlas does not guess a system. Each mapped connection whose system is not tracked, with the offer to track it. Each mapped connection with an identifier whose scope is not known, as a numbered question in the words of `atlas_map_connections`. The system of a repo has no identifier, and it is no question.
    6. Gaps: the counts of validation failures, of datasets and fields without a term, and of gap statements in force, from the gap report.
    7. Setup questions: one numbered question for each tracked system that the gap report lists under missing required fields: which database product it is. No other question.
    8. The export: the tool exports as `atlas_export` does without a path, and gives its first line, the file and the counts. A refused export gives the refusal.
3. Each part takes its facts from the function that the tool of that fact uses, so the report and that tool cannot differ.
4. The limits are fixed: ten items in a list, five questions. A cut list says how many more exist and which tool lists them all.
5. A project that tracks nothing gets the answer of `atlas_report`, and no build is recorded.

## 16. How each question is answered

| Question | Statements | Tools |
|---|---|---|
| Which columns does a service need? | Access with mode `read` by processes whose home is the service's codebase. A class that maps columns reads each mapped field. | `atlas_about` on the codebase lists its processes. `atlas_query` on `access` joined with `thing`, with the codebase key as a parameter, as in `where thing.container = :codebase`. |
| Where does a column come from? | Derivation, followed toward the origin. A field also follows the dataset-level derivations of its dataset. | `atlas_upstream` |
| Which process populates a table? | Access with mode `write`. The process of a derivation. | `atlas_about` on the dataset. |
| Partial traces and renames? | Gap on the thing or process where a trace stops. Derivation with `identity` for a rename. An indirect transformation for a partial input. | `atlas_upstream`, `atlas_downstream` |
| Which upstream systems are in use? | Derivation upstream of the datasets that the organization's processes write. Each key names its system. | `atlas_upstream`, `atlas_query` |
| Which columns hold the same data under different names? | Meaning of each field to one concept. A `narrower` match with its restriction for a subset. | `atlas_query` on `meaning` by concept, with the concept key as a parameter, as in `select asset, match from meaning where concept = :concept`. `atlas_about` on the concept. |
| Which filters must a query apply? | Rule scope, propagated as section 13 describes. | `atlas_rules` |

## 17. Concerns
1. Names that agents choose can still differ between units. Two units can declare one dataset under two keys. The claim-task result lists declared things whose names occur in the unit. A problem line suggests keys with the same last name. The boundary checks the path of a process in code (section 11.3). A same-as statement merges two keys for one thing (section 4.9).
2. Two agents can still declare two rules for one condition if they spell the expression differently. The boundary compares expressions only after it removes differences of whitespace and letter case.
3. Claims by a script are never reviewed. The atlas treats them as exact, but they stay unverified.
4. Claims that a verifier adds stay unverified. A unit gets one review only.
5. Claims with a report as evidence are never reviewed. A person's verdict is the only way to change their state.
6. Text fields that copy the source can differ in form: letter case, quotes, a data type spelling. The review comparison ignores whitespace and optional fields that only copy the source. A difference in a required text field sends a correct claim to judgment. In the rendering, two spellings of one data type show as two types.
7. A reading keeps a claim when its quote occurs anywhere in the new text. A short quote can occur in another place of the document, after the cited lines changed. The claim then stays in force, and a stale claim comes back. A rejected statement is likewise not claimed again while its short quote occurs anywhere in the unit.
8. A kept claim cites the lines of the revision where it was read. In the new revision, the quote can be on other lines.
9. Agent SQL is not parsed. Functions such as `char` can still build text. Authorizer, read-only connection, length limit and time bound limit it.
10. The verifier's tier is set in its subagent definition. A harness can ignore that setting or map the top tier to a weaker model. The server cannot check this. The agent name and model that a worker passes are self-reported. The rule that a worker never reviews its own extraction, and the rule that a verifier never upholds its own claim, use these names.
11. The person's name in `atlas_record_verdicts` is an argument. The tool does not verify it. A person's latest verdict overrides all verdicts of agents.
12. A lookup takes no write lock. It reads the last committed state, also while a build writes.
13. The rendering of a dataset changes when other knowledge of the dataset changes. Claims whose quote is gone from the new rendering go stale, and the changed units are extracted and reviewed again.
14. A rendering shows no field-level derivations. A meaning task cannot see where a single field comes from.
15. The atlas is local to one data directory. Another machine has its own atlas. Programs share one by reading or copying the database file.
16. A declaration that goes stale removes the thing from the declared keys. Claims in force that mention that thing stay in the statement tables.
17. A claim with the same statement and evidence from a second producer has the same id. The database keeps only the first.
18. A physical replica that a process reads is not recorded.
19. A target table that a process decides at run time is not declared. The trace has a gap on the process only, and no dataset shows the gap.
20. A glossary formula that names no field cannot be stated. A formula needs fields as its inputs.
21. The model cannot hold these kinds of knowledge yet: the definition of a view or routine as a statement (it is kept only as a document), schedules and the order in which processes run, value domains and units of measure, data volume and quality, and access rights. Knowledge that fits no statement type is not stored.
22. A catalog foreign key can refer only to a dataset in the same system. A rows file holds one system. An agent or a person can state a foreign key between two systems. Its export is a custom foreign key unless both systems are relational.
23. The first search by meaning downloads vexicon, its dependencies and an embedding model. Until the index is built, `atlas_find` answers without it.
24. The vexicon proxy of another plugin and the adapter run two vexicon processes on one data directory.
25. A build whose tasks stay open, such as an abandoned one, keeps the index paused. `atlas_find` then searches an index that misses what the build added, until a build tool commits with no open task.
26. In vexicon 0.7.2, `download_embedding_model` fails while the Hugging Face hub cache directory does not exist. The server creates it before it starts vexicon, resolved as Hugging Face resolves it: `HF_HUB_CACHE`, else `HF_HOME/hub`, else `XDG_CACHE_HOME/huggingface/hub`, else `.cache/huggingface/hub` in the home directory. If it cannot create it, the index stays empty, and `atlas_find` answers without it.
27. Excluded directories are skipped after the glob. The glob of a pattern with `**` still walks them, so a large `node_modules` makes `atlas_estimate` and `atlas_read_tracked` slow, not costly.
28. The estimate counts files only, not tokens. The definitions of a catalog import are not counted. A file of a repo or a document source that was read before and still waits to be extracted counts as unchanged.
29. `atlas_read_tracked` deletes an imported rows file, as `atlas_import_catalog` does. The next build needs a new export at the same path.
30. The state in `atlas_tracked` comes from documents and tasks. A repo whose files changed on disk still shows `built` until a build reads them. `atlas_estimate` shows the change.
31. The category checks of the boundaries look at the statements of one submission and the claims in force. A stale or rejected category claim that comes back into force can close a parent chain into a cycle. The boundaries do not see it, and the index keeps the cycle. The export does not write it (section 15.1, item 9).
32. Two project ids with one bare form share one default glossary.
33. A concept declared in two projects has two default glossaries. The boundary accepts a category of either. The export anchors the term to one, and a categorization into the other is not exported, with the reason `conflict`.
34. Migration 0012 has no downgrade. The earlier schema cannot hold the new statements.
35. A store that an earlier version wrote holds no name row for the written name of a declaration. Only a declaration that is recorded after the upgrade, or that returns to force after it, gets the row. No migration adds the rows. Until then a search finds its element only by the name of its oldest declaration and by its other names.
36. Migration 0013 has no downgrade. The earlier schema cannot hold the new statements.
37. Joins that catalog imports before migration 0013 wrote from foreign keys stay in force while their quotes occur in the rows file. The same rows file then gives a foreign key and a join for one constraint.
38. The owner of a tracked thing and an owner statement are two facts. Tracking with an owner writes no owner statement.
39. Migration 0014 has no downgrade. The earlier schema cannot hold the kinds and the reader versions.
40. The digest of a reader covers its own files and `atlas/units.py` only. A change to another module that a reader calls, such as the statement models, gives the reader no new version. A change of form only, such as a formatter's, gives it one.
41. The extractor is one prompt for every kind that an agent reads. A new version of it reads every document of an agent again, of every kind. The verifier prompt has no version.
42. A transcript whose file changes is read only when it is registered again. `atlas_read_tracked` says so for each transcript.
43. The keys of document sources and transcripts are not things. Two projects that track a source under one key share its documents, as no declaration claims the key for one project.
44. A transcript is not parsed. A passage has a speaker only when the finding that cites it names one.
45. A folder that the read does not enter is one part. The count of files below it is not known.
46. Another name of an open list is kept in its form. Two agents can write two names for one kind, such as `data_lake` and `lake`. No check merges them.
47. A reference key of a kind that this version does not know is the key of an open element at each boundary (section 4.7). So a kind that a later version adds is an open element for this version. A stored claim whose reference has a kind that this version does not know is read as an unrecognized claim.
48. The server refuses an inferred finding only for a claim that it names and that is missing or out of force. It does not check that the claims show the statement, or that the things that it mentions are declared.
49. The plural rule of the exact inference removes only the endings `s`, `es` and `ies`. An irregular plural, such as `people` of `person`, does not match its singular, so such a dataset is no home of its key name.
50. A claim that rests on an inferred claim of another dataset goes stale when a later run of that dataset no longer states that claim on the same basis. It stays stale until an infer task of its own dataset runs again.
51. A trace and the rules resolve merges at the elements of the group of the start and at the ends of each derivation. The rule walk of `atlas_rules` does not go on from an element merged into a container or a source that the walk reaches. A field merged into a field of a dataset of another group counts for the group of its own container only. A merged dataset can still have its own infer task. Its context is then the context of its group.
52. The kept element of a group depends on the declarations and the merges of a person only. A later declaration in force that is earlier by its recorded time, such as one that a reset restores, can change it. Each key still answers, as a key of a merged element answers for the kept element.
53. A merge that an exact rule or a person states can join two concepts that a concept relation in force links, and the export then writes a relation of the term with itself.
54. The budget does not read the record of a build (section 9.4). The budget holds for one call of `atlas_plan`. A second plan after the extract tasks of the earlier plan are done starts a new budget. `atlas_relink` opens tasks outside the budget.
55. The fixed run of the acceptance tests does not extract the dataset renderings that `atlas_add_datasets` writes. Its second run thus does not check that `atlas_map` lists no document. The fixed inferences cite claim ids that the content of the fixture files fixes. A change to a cited fixture file needs new ids in the fixed inferences.
56. A reader can name a wrong speaker whose label is in the text. The check does not find that. A wrong speaker changes only the authority step of the order of sources.
57. A claim of an older store whose passage lay in more than one turn has no speaker after the migration, until its unit is extracted again.
58. A pair of declared concepts that the matcher leaves out as unclear gets no relation, so `atlas_concept_matches` lists it again at the next match step. Each such listing costs one judgment of the matcher.
59. Two wordings of one field can differ in substance, such as two definitions of a concept with different rules. The report lists them as a wording conflict and does not ask the user. The class of a conflict comes from the field, so the report cannot tell such a pair from two wordings of one meaning.
60. The window of a build rests on recorded times. A store that two machines write with clocks that differ can show a claim in the window of another build, or start no new build for a claim that is recorded with an earlier time.
61. A mapped connection with an identifier and without a scope is an open question in each report of a build, also when the user meant all of its source. The map cannot tell a scope that is not known from all of a source.
62. The list of failed tasks in the report of a build is the list of `atlas_progress`. Its cut line counts the other failed tasks and names no tool, as no tool lists every failed task.
63. The picture of a codebase can be wrong. Every reader of its files then gets a wrong context, and the plan groups the files by wrong parts. The context is no evidence, so a claim still rests on cited lines. A wrong context can still steer what a reader looks for.
64. The survey of a large source must stay small. The limit of summary lines holds for each folder, so a source with many folders still gives a long survey. The survey reads the whole text of the codebase and of every other tracked codebase in one call, from disk where the store holds no text.
65. The match of names in the survey is a match of text. A short or common name, such as a dataset named `data`, occurs in many files that do not mean it, and a name that a file writes in another form is not found.
66. A part declaration of an agent and one of a person are two declarations of one part. The single-value choice selects the declaration of the person, so the prefixes of the other declaration stop counting. A person who moves a prefix to another part declares both parts again.
67. A part has no rename and no removal. A part with another name is a new part. The old part keeps its prefixes until a person rejects its declaration with `atlas_record_verdicts`, and until then the new part cannot take them.
68. A key that starts with `part:` was the key of an open element of the kind `part` before parts of a codebase existed. A stored claim keeps its open element, as it stores the kind apart from the key. A key `part:` that a caller writes now means a part of a codebase, so such an open element is not found by its key.
69. The survey before a choice of files takes every file that the listing of the repo gives. Its parts cover files that the build does not read, and its counts of datasets and concepts include them.

## 18. Concepts and modules

| Concept | Module in `catalog/server/src/agent_skills_mcp/` |
|---|---|
| Bare names, claim ids, other names of open lists, the form of an open name | `atlas/base.py` |
| Things, references, keys | `atlas/refs.py` |
| Statements, comparison key | `atlas/statements.py` |
| Claims, evidence, producers, verdicts, claim states, readings, the quote check of kept claims, the reading of a changed document, unrecognized claims | `atlas/claims.py` |
| Units, windows, revisions, line splitter | `atlas/units.py` |
| Accepted or refused: the result of a boundary, and the problem lines of input that does not parse | `atlas/boundary.py` |
| Extraction boundary, rule check | `atlas/submission.py` |
| Review and judgments, a person's verdicts | `atlas/review.py` |
| Judgments of the matcher: answers, their statements, basis claims and checks | `atlas/matching.py` |
| Controlled declarations | `atlas/declaration.py` |
| The glossaries of a term at a boundary, category cycles, terms in a category of another glossary | `atlas/glossary.py` |
| Catalog import, file names of catalog documents | `atlas/catalog.py` |
| Engines, pragmas, the authorizer, the time bound, migration at open | `atlas/db.py` |
| Tables and the view | `atlas/orm.py`, `atlas/migrations/` |
| Statement builders | `atlas/queries/` |
| Record writes, state changes, lookups, rule propagation, SQL from an agent | `atlas/index.py` |
| What the index knows of one dataset | `atlas/datasets.py` |
| Values of SQL from an agent, table descriptions | `atlas/agent_sql.py` |
| Tasks and leases | `atlas/ledger.py` |
| Text lines of results and renderings | `atlas/render.py` |
| Projects, the default glossary of a project | `atlas/projects.py` |
| Build operations of one project | `atlas/service.py` |
| Path prefixes and the part of a file, the picture of a codebase, the context of a file task, prefixes that two parts share | `atlas/parts.py`, `atlas/statements.py` |
| The survey of a codebase: folders, held datasets and concepts that its text names, codebases that share datasets | `atlas/survey.py` |
| Tracked things, repo layout, excluded directories | `atlas/tracking.py` |
| Search index of things: entries, stamp, port, sync, `atlas_find` order and reasons | `atlas/search.py`, `atlas/queries/search.py` |
| Vexicon adapter of the search index | `vexicon_search.py` |
| Question set | `atlas/evaluate.py` |
| Support of a claim | `atlas/support.py` |
| Single-value choice, its steps, and the single-valued field of a statement | `atlas/precedence.py` |
| Source kinds, the source orders, the standing of a person, the person of a speaker label, the kind of a file of a repo | `atlas/sources.py` |
| Reader names and versions, due readers | `atlas/units.py`, `atlas/readers.py` |
| Exact inference of joins, type families, inferred findings and their check, where a trace stops | `atlas/inference.py` |
| Coverage of a read: parts, statuses, reasons, the table | `atlas/coverage.py` |
| The packaged Atlas model files, type definition models | `atlas/apache/typedefs.py`, `atlas/apache/models/` |
| Atlas instance models: entities, relationships, export info | `atlas/apache/instances.py` |
| Custom type names and definitions | `atlas/apache/custom.py` |
| The mapping of claims to Atlas elements, single-value choice, statements not exported | `atlas/apache/mapping.py` |
| Validation against the type definitions | `atlas/apache/validate.py` |
| Archive layout and bytes | `atlas/apache/archive.py` |
| Gap report | `atlas/apache/gaps.py` |
| The record of a build, its window, and what the window shows | `atlas/builds.py` |
| The names of open forms with their counts | `atlas/open_names.py` |
| Read the store for the export, write the archive | `atlas/apache/store.py` |
| Groups of keys that pairs lead from each one to each other one: cycles of derivations and of homes | `atlas/cycles.py` |
| The kept element of each group of merges | `atlas/merges.py` |
| The merges that exact rules show | `atlas/merge_rules.py` |
| Tools | `tools/atlas_build.py`, `tools/atlas_lookup.py`, `tools/atlas_track.py`, `tools/atlas_export.py`, `tools/atlas_report.py` |
| The fixture corpus: a repository, a catalog rows file, a glossary, a transcript, the fixed output of the workers and the reference model. The path is from the repository root | `tests/atlas_fixture/` |
| The scoring command: the recall and the precision of the terms, term assignments and derivations of a store against a reference model. The path is from the repository root | `tests/atlas_score.py` |

## 19. Inference
An inferred claim states what other claims show. It never cites a source of its own.

### 19.1 Inference evidence
1. Inference evidence holds the ids of the claims that the statement rests on, at least one, each once. They are stored in id order, so one set of claims gives one claim id.
2. It holds a method. The method is a name of an open list: `key_name`, `key_name_ending`, `index_name`, `names_and_use`, `source_trace`, `path_container`, `same_name`, `same_concept_name`, `same_person_name`, `same_key_path`, `concept_match`, or another name in its form. The matcher states a claim of the method `concept_match`: the definitions of two concepts show how they relate (section 14.1.1). Only the atlas states a claim of the method `path_container` (section 19.5), `same_name` (section 19.3), `same_concept_name`, `same_person_name` or `same_key_path` (section 19.7).
3. It holds a reason: a few plain words on why the claims show the statement.
4. A statement of any kind can have inference evidence.
5. The support of an inferred claim lists its method, its reason and the support of each claim that it rests on, in claim id order. It holds no number.
6. A lookup shows an inferred claim with `inferred by`, its method, its reason, and after `resting on` each claim that it rests on with its state and its citation.
7. The export writes the evidence of an inferred claim with the evidence kind `inference`, its method, its reason and the ids of the claims that it rests on. It links it to no source.
8. A claim and the claims that it rests on are rows of `rests_on`. A claim can rest on an inferred claim.

### 19.2 Order and force
1. In each source order, an inference comes after every source kind (section 15.4, item 7). A written value comes before an inferred one.
2. A person can uphold or reject an inferred claim. An inferred claim that a person upheld comes first by the person step.
3. The state of an inferred claim follows its basis. It is stale while a claim that it rests on is not in force, and back in force when all of them are. A loss of basis writes no mark.
4. The mark `withdrawn` is only for a run that no longer states the claim, and for an inferred gap whose subject is no longer where a trace stops (section 19.3).
5. An inference run that states the claim again gives it the mark `restated`. The claim then follows the other state rules again.
6. An inference run that no longer derives one of its claims, while each claim that it rests on is in force, gives it the mark `withdrawn`. A claim with a basis out of force follows its basis: the run neither restates nor withdraws it.
7. The latest mark of a claim counts. A claim whose latest mark is `withdrawn` is stale, unless the latest verdict of a person upholds it. A claim that a person upheld is stale only while a claim that it rests on is out of force. Its basis is to it what the quote is to a passage that a person upheld.
8. When a claim enters or leaves force, the state of each claim that rests on it is computed again, and so on along the claims that rest on those.
9. The verifier never reviews an inferred claim. The review plan takes passages only.
10. A rendering of a dataset leaves inferred claims out.
11. A reset of the build removes the claims of agents, the inferred ones included, and each claim that rests on a removed claim, along the whole chain. An inferred claim of the exact inference stays only when nothing that it rests on was removed.
12. A later infer task of a dataset replaces an earlier one. When a run of an infer task ends the task as done, each inferred claim that an earlier run of an infer task of that dataset stated, and that this run does not state again, is withdrawn. A claim whose latest person verdict upholds it is not withdrawn, and it stays in force (item 7).
13. Claim ids do not hold the task, so the runs of the infer tasks of two datasets can state one claim. The latest completed run of a dataset is the run of its latest infer task that ended as done. A claim that the latest completed run of another dataset states is not withdrawn by item 12. Each such run records the claim in `inferred_in`.

### 19.3 Exact inference
1. `atlas_infer` reads the claims in force of its project and states claims in it. It reads no file and asks no model. One set of claims in force gives one result.
2. Only a primary key with one field is a target. Only a primary key that a claim in force states is used. No primary key is inferred from a name or an index.
3. The words of a name are split at `_`, `-`, blanks and the borders of camel case, a run of capitals included, and compared without case. Two words are equal when they are equal after an ending `ies` becomes `y`, or after an ending `es` or `s` goes.
4. The key name of a key field is its words when they hold a word of the name of its dataset. A key name that holds no such word is generic, such as `id`: the key name is then the words of the dataset's name followed by it.
5. A dataset is the home of a key name when its words are the key name without its last word, or when the key name holds each word of the dataset's name.
6. A field of another dataset of the same system joins the key field when the words of its name are the key name. The method is `key_name`. A field of any dataset of the system, its own included, joins it when its words end with the key name and are more. The method is `key_name_ending`. A key field never joins itself.
7. Of the keys that a field matches, only those with the longest key name are joined: a field named for a whole key name does not also join a key whose name is its last words.
8. When some of those keys are of a home of their name, the field joins only those. When none is, it joins each, and the reason says how many datasets of the system have a key with that name.
9. A field that is itself the single field of the primary key of its own dataset joins only the key of the same name of a home, `one_to_one`, when its own dataset is not a home. Otherwise it joins nothing.
10. Any other join is `many_to_one`, from the field to the key field.
11. When both data types are known to the inference, they must be of one family: number, text, uuid, time, boolean or binary. The family of a data type is read from its first word, without its size. A data type that the inference does not know does not stop a join.
12. No join is stated where a relationship or a foreign key with one pair, whose evidence is not an inference, is in force on the same pair of fields.
13. The claim rests on the declaration of the field, the primary key claim and the declaration of the key field. Of several declarations in force of one field, it takes the earliest that gives a data type, else the earliest.
14. The producer is the script `infer`.
15. A field joins by its index when it is the single field of an index in force whose name starts with the word `FK`, and nothing blocks it. A join or a foreign key in force whose evidence is not an inference blocks the field when the field is on its many side (item 22), to any target. A join of the methods `key_name` and `key_name_ending` of the same run blocks the field on its left side too. No other inferred join blocks it, so a join of the reasoner never takes the place of an exact join. The rule of item 12 holds too: no join by an index is stated on a pair of fields that a source join or foreign key with one pair holds, in either order, also when the field is on its referred side. The name of such an index marks a foreign key. It does not name the other dataset.
16. Such a field joins the single field of the primary key of a dataset of its system, not its own, whose name words the words of the field's name hold, by the rules of item 3. Only a dataset whose key field and the field have data types that agree by item 11 counts. The choice of item 17 is among those datasets.
17. Of the datasets that match, the one with the most name words wins. When several have the most, the field joins nothing. A field takes one join by its index at most. Of several such indexes on one field, the earliest counts.
18. The method is `index_name`. The join is `many_to_one`. It rests on the index claim, the declaration of the field, the primary key claim and the declaration of the key field. The reason names the index, says that its name marks a foreign key, and names the dataset whose name the field holds.
19. A second run adds no claim that the atlas holds. A claim of an earlier run that the run derives again is restated, also when an earlier run withdrew it, so it comes back in force. A claim that a person rejected last is not restated. A claim of an earlier run that it no longer derives is withdrawn and goes stale, unless a claim that it rests on is out of force (section 19.2, item 6). Only a claim in force is withdrawn. A claim that is out of force already gets no mark, and the answer does not count it.
20. After the joins and the gaps of items 21 to 34, `atlas_infer` states path containers (section 19.5). One query finds them from the thing rows: each container on the key path of a declared thing that no thing row declares, with its witness. Only the record of each witness is read, so a run with nothing to state reads no element record. A container whose witness record this version does not recognize is left out, and the run goes on. For each declared element in force of the project whose key path holds a container that no claim in force declares, it states the container. The witness is the element with the smallest key that holds the container. A path container claim is no such element. The producer is the script `containers`. The run never withdraws a path container claim. A second run states nothing new.
21. After the joins of items 6 to 18 are stored, `atlas_infer` states the joins of a name. A declared field takes the join that the fields of its name take when all of items 22 to 26 hold.
22. No join in force holds the field, on either side. A join of the method `same_name` does not count here (item 30). The field is not the single field of a primary key in force of its dataset. A key field is the target of joins, so the fields of its name join it and it joins none of them. A field on the one side of a join is the target of that join in the same way. The many side of a join is the left of a `many_to_one` or a `one_to_one` join, the right of a `one_to_many` join, both sides of a `many_to_many` join, and the fields of a foreign key. The one side is the other side. A `many_to_many` join has no one side.
23. A support is a join in force of one pair, of any evidence, whose many side is a field of another dataset of the same system as the field. The name of that field in its key form (section 3, item 4) equals the name of the field in its key form. Its data type equals the data type of the field: compared without case, with one blank between words. A field without a data type matches only a field without one. A join whose two sides are in one dataset is no support.
24. Each support has the same field on its one side. When two fields are on the one side of supports, the rule states nothing. That field is not the field itself.
25. The supports come from at least two distinct datasets.
26. The data type of the field and the data type of the joined field agree by item 11. The pair is not blocked: a join in force of any evidence on the pair, in either order, blocks it, and so does a join on the pair that a person rejected last.
27. The joined field can be in the dataset of the field, such as the field of the person who last edited a record of the people dataset.
28. The join is `many_to_one`. Its method is `same_name`. Its producer is the script `same-name`. The reason names the two supports and the joined field.
29. The claim rests on the declaration of the field and on two supports. The supports are in order of their recorded time, then of their claim id. Of the supports of each dataset, the first counts. Of those, the first two are the basis. The basis does not grow with later runs.
30. A join of the method `same_name` is no support of this rule and blocks no field and no pair of it. So the rule makes no chain.
31. A claim of an earlier run that the run derives again is restated. One that it no longer derives, while its basis is in force, is withdrawn (item 19). When a support leaves force, the claim follows its basis and goes stale. The next run states the join again from the supports that remain, when items 22 to 26 still hold. Two runs over the same store give equal results.
32. Then `atlas_infer` checks each inferred gap in force of a missing derivation whose subject is a dataset or a field. The gap says that the upstream trace stops at its subject. A dataset is still such a subject while it is a stop by the rule of section 19.4, item 5. A dataset of a group of merges is such a subject while its group is a stop. A field is still such a subject while its dataset is a stop that lists no field, or a stop that lists the field.
33. A gap whose subject is no longer such a subject no longer follows. The run gives it the mark `withdrawn` (section 19.2, item 6). A gap whose latest person verdict upholds it is kept. The run does not restate a gap: the next infer task of its dataset states it again when the trace stops there again.
34. A gap from a source, a passage or a report, is never touched by this check. The answer of `atlas_infer` counts the inferred gaps that no longer follow, apart from the joins.

### 19.4 Reasoned inference
1. The reasoner is the agent `atlas-reasoner` on the mid model tier. It runs infer tasks.
2. `atlas_plan_inference` plans one infer task for each dataset rendering at its latest revision that has no infer task of the current reasoner version, and pends again one that a newer reading ended. The task records the reasoner version that planned it. A new reasoner version ends the infer tasks of the earlier version as superseded and plans them again. It never ends an extract task or a review task. The unit is the whole rendering. The tasks of the datasets of one namespace form one batch, named after the namespace. A dataset outside namespaces is in the batch of its system.
3. The claim-task result of an infer task gives the rendering, the claims in force about the dataset and its fields with their ids, each process that writes the dataset or one of its fields with each access claim in force of that process, and the datasets where the upstream trace of the dataset stops (section 10, item 9). A writer that no access claim shows reading a dataset or field other than the dataset of the task and its fields is marked `reads no other dataset`. A fact that a login or a user may insert into the dataset shows as an open relation or an open field value that mentions the dataset or one of its fields, and the task lists it with the other claims. A stop where derivations give some fields lists the declared fields that no derivation gives. A run of an infer task states the dataset anew. The claims that the completion of the task can withdraw are the inferred claims that a run of an infer task of the same dataset stated, without those whose latest person verdict upholds them. Each part of the result is computed as if those claims were not in force: the list of claims, the writers with their access claims and their mark, the stops of the trace with the walk that reaches them, and the fields that no derivation gives. The completion withdraws those of them that the run does not state (section 19.2, item 12), without those that the latest completed run of another dataset states (section 19.2, item 13). So the set that the task hides can be larger than the set that its completion can withdraw. The task hides a claim that another dataset shares, so the run states the dataset anew from the claims of the sources. The completion keeps that claim, as the latest completed run of the other dataset still states it. A stop on another dataset that has an infer task carries the mark `has its own task`, in any state of that task. The task of a dataset of a group of merges reads the group. Its claims are the claims in force that mention a member of the group or a field of a member, each with its statement as stored. Its writers are the processes that write a member of the group or a field of a member. Its stops are those of the trace of the group (item 5). A stop on another group carries the mark `has its own task` when a member of that group has an infer task. The inferred claims of the exact inference and of the infer tasks of other datasets stay in the result.
4. A dataset is fed when a dataset-level derivation in force gives its data. It is also fed when derivations in force give the data of some of its fields and of each of its declared fields. Any other dataset is not fed, also when derivations give some of its fields. A dataset that declares no field and whose fields some derivation gives is fed, as no declared field lacks a derivation. A dataset of a group of merges is fed or not with its group. A group is fed when a derivation in force gives any member of the group, or a field of any member. A field that no merge holds counts for the group of its dataset. The declared fields of a group are the fields of all its members, each as its kept key, each once.
5. The upstream trace of a dataset reaches the dataset, the fields of each dataset that it reaches, the dataset of each field that it reaches, and the source of each derivation in force whose target it reaches. It stops at each declared dataset that it reaches and that is not fed, the dataset itself included. A cycle of derivations ends the walk, as a thing is reached once. The trace of a dataset starts from each member of its group of merges. A trace that reaches one member of a group goes on from each member of that group. A stop is named by the kept key of its group. A dataset that no merge holds is a group of one member.
6. When the trace has no stop, the infer task says `none` and that each dataset of the trace is fed.
7. `atlas_upstream` of a dataset shows the stops of its trace, from the same computation as the infer task. It leaves no claim out: it shows the store as it is, while the infer task leaves out the claims of item 3. A trace from a field shows no such line, as the rule of item 4 is for a dataset.
8. The reasoner may call `atlas_find`, `atlas_about`, `atlas_upstream`, `atlas_downstream` and `atlas_concept`. It reads no file.
9. The reasoner states names, descriptions, derivations, accesses, meanings, relationships, gaps and open relations. It declares nothing.
10. It states a description of the dataset only when none is in force, and a description of a field only when the task shows the field.
11. A task states nothing for a stop with the mark `has its own task` (item 3). That stop belongs to the task of its dataset. For each other stop, on its own dataset or on another dataset, the task states a source or a gap by the steps of this item and of items 12 and 13. A stop on another dataset without the mark is a dataset with no infer task, such as a dataset of a system that is not tracked. Without this rule, nothing would say what is missing there. The dataset of a task is always a stop of its own trace while it is not fed. It lists its fields where a derivation gives some of them (item 5). For the stop of its own dataset, it states the source that a staging table, a routine or a document claim of the same system shows, in that order. Its steps end only when a source found gives the dataset, or gives each field that the stop lists. A routine whose reads give only other fields is no source of the listed fields, and the reasoner goes on to the next step for them.
12. When no claim of the same system shows a source, it always searches the other tracked systems with `atlas_find` for a routine or a dataset named for the dataset. A routine found so that reads datasets gives a derivation from each, resting on its access claims and on each claim that links the two systems. A dataset found so whose fields match gives a derivation from it. A gap stated without that search is wrong.
13. Only when that search finds nothing, it states a gap with `missing` `derivation`. These causes are names of the open list of causes.
    1. The cause is `entered_by_application` when each process that writes the dataset reads no other dataset, or when the only claim about a writer is an open relation or an open field value that gives a login or a user the permission to insert into the dataset. The gap rests on the access claims of those processes, or on that permission claim, and on the claim that declares the dataset.
    2. The cause is `no_known_source` when no claim says a thing about the writers of the dataset. The gap rests on the claim that declares the dataset and on each access claim that the reasoner read to reach the result.
    3. A claim that says that an application enters the data also gives the cause `entered_by_application`, and the gap rests on it too.
    4. The cause is `generated_by_system` when the system makes the value of an open field itself, such as a sequence or an identity that fills a key. The gap is on that field. It rests on the declaration of the field and on the claim that shows it.
    5. The list of causes is open. When no cause of the list fits, the reasoner writes the cause in a few plain words, in lower case, with `_` between the words. The atlas stores the cause in that form. It never leaves a stop without the mark `has its own task` without a source or a gap.
14. It states a join that the claims miss: a field whose name holds a role and the name of another dataset, or a field that holds the key of another dataset without its name, such as the person who last edited a record, by `names_and_use`. Before the submission, it checks each field of the task that has no join against this step. It also states a meaning of a dataset or field.
15. It never states a fact without a claim to rest on.
16. `atlas_submit_inferences` is a submission tool, as in section 10.2: it refuses each finding that does not parse or that names a claim that does not exist or is not in force, keeps the other findings, and counts the refusal as an attempt. The problem names that claim and says what to do: for a claim out of force, remove that id and rest on claims that the task lists, or drop the finding; for a claim that does not exist, copy each id from the task or a lookup line as written. Only a claim of the project of the task counts. A finding of the method `path_container`, `same_name`, `same_concept_name`, `same_person_name` or `same_key_path` is refused: only the atlas states it (sections 19.5, 19.3 and 19.7).
17. An accepted finding that the atlas holds as a claim is restated (section 19.2, item 5). A finding whose statement equals the statement of a claim that a run of an infer task of the same dataset stated, on an equal set of claims, restates that claim. No new claim is added, and the earlier claim keeps its id, its method and its reason. A statement on another set of claims is a new claim.
18. `atlas_submit_findings` refuses an infer task, and `atlas_submit_inferences` refuses every other task.
19. One inferred gap holds for each subject and cause. A gap finding whose subject and cause equal those of an inferred gap in force adds no claim, whatever its basis. It restates that gap, and the run records the gap as one that it stated. The same holds for a second such finding of one submission. The answer counts it with the findings that the store holds already. Of two gap findings of one submission with one subject and cause, the first adds the claim. The answer counts the second with the findings that the store holds already. A gap from a source does not count here.

### 19.5 Path containers
1. A reader that declares a field, a dataset, a namespace or a process does not always declare the things that its key path holds: the dataset of a field, the namespaces that the leading names of a dataset or namespace path name, the system of each of these, and the system that is the home of a process. These are its path containers. A codebase, a glossary and the home of an open element are not path containers.
2. When a submission of an extract or review task declares an element, each path container that no claim in force declares gets a claim. A path container claim in force counts as such a claim. The atlas states it as an inferred claim. Its statement declares the container. Its method is `path_container`. Its producer is the script `containers`. A review task states the containers of each finding that it accepted, as an extract task does.
3. The extraction boundary takes a container of a declaration of the same submission as declared. A finding that mentions such a container is accepted with the declaration. A container that only the key path of a refused finding holds counts as declared only by that refused finding. A declaration that stays out of force declares no container to the other findings (section 11.4, item 12).
4. The claim rests on one claim, its witness. The witness is the claim of the declared element of the submission that holds the container on its key path and has the smallest key. When two claims of the submission declare the same key, the claim with the smallest id is the witness. A claim of the atlas that states the same statement under another id stands for an accepted finding.
5. The reason names the witness: the key of the witness puts the container on its path.
6. One container gets one claim, whatever the count of elements below it. A later submission that declares more elements below a container that a claim in force declares states nothing for that container and gets no note for it.
7. The basis of a path container claim does not grow. The table `rests_on` holds one row for each path container claim.
8. The state of a path container claim follows its basis by the rule of each inferred claim (section 19.2, item 3). The claim is stale when its witness leaves force. It comes back in force under its id when its witness comes back in force.
9. Two paths state a stale container again, on a new witness: the next submission that declares an element below it, and `atlas_infer` (section 19.3, item 20).
10. A limit of the design: between the withdrawal of a witness and the next submission or `atlas_infer` run, the container has no claim in force.
11. A claim with an equal statement and an equal basis keeps its id. The atlas adds no claim that it holds already.
12. In each source order, a path container claim comes after every source claim, as each inferred claim does. A later source declaration of the container wins by that order. The lookup shows the source declaration first.
13. Two runs over the same sources, in the same order, give equal claims: the witness, the reason and the id are equal.
14. A path container claim of a project rests only on a claim of that project. A declaration in force of another project counts as a claim that declares the container.
15. No run withdraws a path container claim. An infer task does not: the claim is no statement of an infer run, and `inferred_in` does not hold it. `atlas_infer` does not: it withdraws only the claims of the scripts `infer`, `same-name` and `same-as`, and inferred gaps (sections 19.3 and 19.7).
16. The result of the submission holds one note that names each container that the submission stated (section 11.4, item 11).
17. A reset of the build removes a path container claim with the element claim that it rests on (section 19.2, item 11).
18. `atlas_declare` and the catalog import state no path container themselves. `atlas_infer` states the path containers of their elements as of each other element in force, such as the namespace of a dataset that a rows file declares.
19. While the latest verdict of a person on a path container claim of a key rejects it, no path container claim is stated for that key, by a submission or by `atlas_infer`. The rule does not touch a source declaration of the container.

### 19.6 Cycles of derivations
1. Two derivations can give data in opposite directions, from A to B and from B to A. A longer chain can close a cycle too. The atlas refuses neither. Each claim stays, with its sources, in the usual order.
2. Each walk along derivations reaches a thing once. So `atlas_upstream`, `atlas_downstream` and the upstream trace of an infer task end on a cycle. The export maps each derivation once and walks none, so it ends too.
3. A cycle is a group of things that the derivations lead from each one to each other one, through the source and the target of each derivation.
4. `atlas_upstream` and `atlas_downstream` name each cycle of the derivations of the trace once, with the keys of its things in order. The gap report of the export names each cycle of the derivations in force once (section 15.7).
5. A cycle gives no conflict record.

### 19.7 Merges by exact rules
1. `atlas_infer` states the merges that exact rules show, after the joins. Each is a same-as claim (section 4.9). Its producer is the script `same-as`. It rests on the declarations that show it.
2. Two concepts of one glossary merge when a declared name of one equals a declared name of the other in key form. The method is `same_concept_name`.
3. The declared names of a concept are the name as written of each of its declarations in force and the name of its key. A name statement and an abbreviation are not read. A name statement does not say whether its name is the name of the concept, an acronym, a synonym or an abbreviation, and one acronym can name several concepts. A merge that needs judgement, such as of two synonyms, is for an agent.
4. The glossaries of a concept are those that its glossary statements in force name. A concept without one is in the default glossary of its project.
5. Two persons merge when a declared name of one equals a declared name of the other when both are case folded, without punctuation, with each run of blanks as one blank. Blanks stay: `Ed Ward` and `Edward` are two persons. The method is `same_person_name`.
6. The declared names of a person are the name of each of its declarations in force. A name statement about a person, such as a nickname that two persons share, is not read.
7. An open element merges into a known element when its kind name is a known word for the kind of that element and its name is the key path of that element. The method is `same_key_path`.
8. The known words are `table` and `view` for a dataset, `column` for a field and `schema` for a namespace. The list is open to addition. The rule of kinds of merges reads the same list (section 4.9, item 2).
9. The name of an open element gives its key path: its parts between `/`. The key path of a namespace or a dataset is its system and each name of its path. The key path of a field adds its own name. The two paths are compared part by part in key form.
10. Only one known element may have the key path. When two have it, the open element merges into neither.
11. A merge of a concept or a person goes from the larger key to the smaller key. A merge by key path goes from the open element to the known element. The direction does not decide the kept element (section 4.9, item 13).
12. A merge by a name rests on the earliest declaration in force of each element and on the earliest declaration that gives each element the shared name. A merge by key path rests on the earliest declaration in force of each element.
13. The reason names the two keys and the shared name or the key path.
14. A pair of elements that a rejected same-as statement names, in either direction, gets no merge. A rejected merge is never stated again.
15. A pair that two names show gets one merge, by the smallest name in key form. Of several elements that share one name, each merges into the one with the smallest key.
16. A merge of an earlier run that the run derives again is restated. One that it no longer derives, while its basis is in force, is withdrawn (section 19.3, item 19). One store gives one result.
17. The answer of `atlas_infer` counts the merges apart from the joins.

## 20. Acceptance conditions
The implementation is correct when each condition below holds, and the tests named with each condition check it.

1. A run with no user guidance reaches the report and writes it. Tests: `test_atlas_acceptance.py::test_a_run_without_user_guidance_reaches_the_report_and_the_export`, `test_atlas_build_report.py::test_the_report_of_the_fixed_run_has_each_part_with_something_to_say_in_order`.
2. Each passage points to a location in the stored text of a registered source. Tests: `test_atlas_submission.py::test_finding_outside_the_form_is_refused_with_its_place`, `test_atlas_service.py::test_plan_needs_each_non_blank_line_once`.
3. Each quote is in the stored text of the cited revision, with each run of whitespace counted as one space. Tests: `test_atlas_submission.py::test_quote_may_differ_from_the_lines_in_spacing_only`, `test_atlas_service.py::test_changed_line_makes_only_its_claim_stale`.
4. The coverage report lists each part of each source as read, skipped with a reason, or failed. Tests: `test_atlas_sources.py::test_coverage_lists_each_part_of_a_repo_with_its_status_and_the_gap_report_lists_the_unread`.
5. A second run on unchanged sources adds no statement and removes none. Tests: `test_atlas_acceptance.py::test_a_second_run_on_unchanged_sources_adds_no_statement_and_removes_none`, `test_atlas_sources.py::test_a_second_build_on_unchanged_sources_adds_and_removes_nothing`.
6. A run that stops continues with no lost statement and no duplicate statement. Tests: `test_atlas_ledger.py::test_lease_expiry`, `test_atlas_build_tools.py::test_findings_sent_again_are_kept_once`, `test_atlas_service.py::test_submission_after_the_lease_ended_and_another_worker_claimed_is_refused`.
7. The qualified name of each element is unique and is the same after a second run, a change of name and a merge. Tests: `test_atlas_acceptance.py::test_a_second_run_keeps_each_qualified_name_and_identifier`, `test_atlas_written_names.py::test_the_term_keeps_its_qualified_name_and_guid_through_a_change_of_name_and_a_merge`, `test_atlas_export.py::test_identifiers_are_version_5_uuids_of_type_and_names`.
8. No run overwrites a decision of the user. Tests: `test_atlas_service.py::test_person_upheld_verdict_survives_an_unrelated_edit`, `test_atlas_service.py::test_rejected_claim_stays_rejected_when_its_file_changes_or_goes`, `test_atlas_report.py::test_a_value_that_a_person_upheld_is_selected_and_decided_by_a_person`.
9. Each conflict is in the report. Tests: `test_atlas_report.py::test_two_data_types_give_a_question_with_the_value_that_lookups_show_first`, `test_atlas_report.py::test_two_descriptions_give_no_question_and_one_entry_in_the_part_of_wordings`, `test_atlas_report.py::test_the_report_names_each_claim_that_the_export_leaves_out_for_a_conflict`.
10. A worker that reads source text has only the tools that claim a task, submit findings, submit judgments and search the store. Tests: `test_atlas_acceptance.py::test_a_worker_that_reads_source_text_has_only_claim_submit_and_search_tools`.
11. The export passes validation, or each failure is in the gap report. Tests: `test_atlas_export.py::test_the_export_of_each_statement_kind_passes_validation`, `test_atlas_export.py::test_the_gap_report_lists_failures_lacking_fields_unlinked_assets_and_gaps`.
12. Each statement is in the export or in the list of statements not exported. Tests: `test_atlas_export.py::test_each_claim_is_exported_or_listed_once_with_its_reason`.
13. Two exports of one store are equal byte for byte. Tests: `test_atlas_export.py::test_two_exports_of_one_store_are_equal_byte_for_byte`.
14. Standard tools open a copy that the copy command writes and read each record. Tests: `test_atlas_store.py::test_copy_writes_one_file_that_sqlite_and_the_server_read`.
15. An older store opens after migration with no lost statement. Tests: `test_atlas_store.py::test_a_store_from_the_oldest_revision_with_claims_keeps_every_claim`.
16. The repository holds a fixture corpus of one repository, one catalog, one transcript and one document, with a reference model, and one command scores a store against the reference. Tests: `test_atlas_acceptance.py::test_the_scoring_command_scores_the_store_of_the_fixed_run`, `test_atlas_acceptance.py::test_the_fixture_corpus_holds_one_repository_one_catalog_one_transcript_one_document_and_a_reference`.
17. A fact that fits no known type is in the store as an open form and is in the export. Tests: `test_atlas_open_forms.py::test_each_open_form_is_accepted_and_stored`, `test_atlas_open_forms.py::test_the_export_holds_each_open_form_and_passes_validation`.
18. A store that holds a name that the code does not know opens, and each command reads it. Tests: `test_atlas_open_lists.py::test_a_stored_name_of_an_open_list_is_read_as_written`, `test_atlas_open_lists.py::test_a_lookup_shows_a_claim_that_this_version_does_not_recognize`.
19. Each lookup of a fact shows its support, and no output shows a score or a level for a statement. Tests: `test_atlas_acceptance.py::test_no_lookup_shows_a_score_or_a_level_of_a_statement`, `test_atlas_support.py::test_a_lookup_shows_the_selected_value_of_a_field_first_and_the_support_of_each`.
