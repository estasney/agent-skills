# data-atlas: model

The atlas collects knowledge about data from catalogs, code, notes and people. The domain model is a set of Pydantic types written by hand. An agent's return must validate against them, and nothing else enters the atlas.

## 1. Principles
1. The model is at the level of the domain: data, how it moves, what it means and how to read it correctly. No type exists for one tool, one convention or one example.
2. A field that needs a judgment is a reference to a declared thing or a member of a closed list.
3. A field is free text only where it copies its source: a name, an expression, a definition, a description.
4. Closed lists come from standards where one exists: OpenLineage for transformations and SKOS for mapping relations.
5. The JSON schema of the statement type is the required form of an agent's return.
6. A statement can mention only declared things. A declaration needs its container.

## 2. Things
A thing has a typed reference. The reference shows its container.

| Thing | Meaning | Container |
|---|---|---|
| System | A deployed data store or application that holds data. | none |
| Codebase | A repository or service that the organization writes and supports. | none |
| Dataset | A collection of records that share fields. | System |
| Field | One named value in the records of a dataset. | Dataset |
| Process | A unit of logic that runs and reads or writes data. | System or Codebase |
| Concept | A business idea, apart from where it is stored. | none |
| Rule | A condition on data. | none |

## 3. Statements
| Statement | What it says | Closed lists |
|---|---|---|
| Declaration | A thing exists. One type per thing. | none |
| Name | A name that people or systems use for a thing. | none |
| Description | What a thing is, in plain words. | none |
| Derivation | A dataset or field gets its data from another, with the process and expression where known. One statement per source. | transformation |
| Access | A process reads or writes a dataset or field. | mode |
| Meaning | A dataset or field stores a concept, in full or in part, with the condition that selects the part. | match |
| Concept relation | One concept is narrower than, an attribute of, or related to another. | relation |
| Relationship | Records of two datasets match on paired fields. | cardinality |
| Rule scope | A rule applies to a system, dataset or field. A reader must apply it, or the data already satisfies it. | status |
| Formula | A concept is computed by an expression over fields. | none |
| Gap | The atlas knows that a derivation, an access or a meaning is missing, and why. | missing, cause |

## 4. Claims and verdicts
1. A claim is one statement, its evidence, its producer and the time it was recorded. A claim is never edited.
2. The id of a claim is a hash of its statement and evidence.
3. Evidence has two shapes, because verification differs.
    1. A passage: a document, a revision, a line range and a quote. A verifier can open it again.
    2. A report: who or what reported it, and what it reported. A verifier cannot open it again.
4. A producer is a script, an agent with its model, or a person.
5. A verdict is a separate record that upholds or rejects one claim. A rejection gives a reason and can name the claim that replaces the rejected one.
6. Conflicting claims are stored together and shown to a person.
7. No record carries a numeric confidence score. A model's score measures nothing, so the evidence and the verdicts replace it.

## 5. Files
1. An atlas is a folder with two subfolders: `claims` and `verdicts`.
2. Each holds JSON Lines files. Each writer appends to its own file, so writers that run at the same time never share a file.

## 6. Index and queries
1. The index is a SQLite database built from the files. It is derived and can be rebuilt at any time.
2. Each statement type has its own table, so an agent can answer a question with plain SQL.
3. The `claim` table holds every claim with its state: unverified, upheld, rejected or contested. The statement tables leave out rejected claims.
4. Four queries need more than one selection.
    1. Upstream: every derivation between a thing and where its data comes from. A field also follows the derivations of its dataset.
    2. Downstream: every derivation between a thing and what is derived from it.
    3. Rules in force: the rules that reach a thing from itself, its containers and its sources. The nearest scope decides. A rule is required if any path delivers it unsatisfied.
    4. Things found by part of a name.

## 7. Handoffs between models
1. Each handoff from one model to another is an interface with a type. The receiving side parses the text, and a return that does not parse is refused whole.
2. An extracting agent returns an extraction: findings, each with one statement, a line range and a quote.
3. The ledger supplies the unit of source, so an agent cannot cite another document.
4. A return becomes claims only if it parses, each quote is in its cited lines, and each thing it mentions is declared.
5. An extracting agent cannot declare a system, a codebase or a concept. The user names systems and codebases, and a controlled step declares concepts.
6. A refusal lists each problem, so the agent can correct the return.

## 8. Use cases
| Question | Statements that answer it |
|---|---|
| Which columns do the codebases need? | Access by processes whose home is a codebase, then Derivation upstream of those fields. |
| Where does a column come from, and is it derived? | Derivation. An identity transformation is a copy. A field with no Derivation in a dataset that an owned process writes is an origin. |
| Which process populates a table? | Access with mode write. |
| What if a trace cannot reach the origin? | Gap on the thing where the trace stops. |
| How do renames and partial inputs appear? | Derivation with transformation identity, or transformation with its expression. |
| Which upstream systems are in use? | Derivation upstream of the datasets that owned processes write. Each reference names its system. |
| Which columns hold the same data under different names? | Meaning from each field to one concept. A narrower match holds the condition for a subset. |
| Which filters must a query apply? | Rule scope with status required, on the dataset, its system, or anything it is derived from. A scope with status holds ends the requirement downstream. |

## 9. Concerns
1. Knowledge that fits no statement type is not stored. A person must extend the model for it.
2. Concepts are things that agents refer to. If each agent declares its own concepts, the same idea gets several keys. Concept declarations therefore need a controlled step.
3. A wrong Meaning creates false duplicates.
4. A reference spells names as the system does. Systems differ in letter case rules, so the submission step must resolve case.
