-- The index of one atlas. It is derived from the claim, verdict and reading files and can be rebuilt at any time.
-- A thing is known by its key, such as 'field:crm/public/customer/email'. Times are UTC in ISO 8601.

-- Every claim, with its state: unverified, upheld, rejected, contested or stale.
-- A claim is stale when it cites a revision of a document that is not the revision of its latest reading.
-- kind is the kind of the statement. evidence_kind is 'passage' or 'report'. A report has no document, revision
-- or lines. record is the whole claim as JSON.
create table claim (
    id text primary key,
    kind text not null,
    state text not null,
    producer_kind text not null,
    producer_name text not null,
    evidence_kind text not null,
    document text,
    revision text,
    first_line integer,
    last_line integer,
    recorded text not null,
    record text not null
) strict;

create index claim_document on claim (document, revision);

-- Each thing that a claim is about, for claims in every state. A declaration is about the thing it declares.
create table mention (
    claim text not null references claim (id),
    key text not null
) strict;

create index mention_key on mention (key);

-- The atlas saw the document at the revision at the time recorded. The latest reading of a document decides
-- which revision its claims must cite.
create table reading (
    document text not null,
    revision text not null,
    recorded text not null
) strict;

create index reading_document on reading (document, recorded);

-- outcome is 'upheld' or 'rejected'. record is the whole verdict as JSON.
create table verdict (
    claim text not null references claim (id),
    outcome text not null,
    producer_kind text not null,
    producer_name text not null,
    recorded text not null,
    record text not null
) strict;

-- The tables below hold the statements of the claims that are neither rejected nor stale.

-- name is the last name of the key. container is the key of the system, codebase or dataset that holds the
-- thing. claim is the declaration in force.
create table thing (
    key text primary key,
    kind text not null,
    container text,
    name text not null,
    claim text not null references claim (id)
) strict;

create index thing_container on thing (container);

-- A name that a claim gives the subject, besides the last name of its key.
create table name (
    claim text not null references claim (id),
    subject text not null,
    name text not null
) strict;

create table description (
    claim text not null references claim (id),
    subject text not null,
    text text not null
) strict;

-- The target gets data from the source. direct is 1 where the source supplies the value (identity,
-- transformation, aggregation), and 0 where it only decides which rows or which value (join, filter and others).
-- process is the process that does it. expression is the source text that computes the target.
create table derivation (
    claim text not null references claim (id),
    target text not null,
    source text not null,
    transformation text not null,
    direct integer not null,
    process text,
    expression text
) strict;

create index derivation_target on derivation (target);
create index derivation_source on derivation (source);

-- The process reads or writes the asset, a dataset or a field. mode is 'read' or 'write'.
create table access (
    claim text not null references claim (id),
    process text not null,
    asset text not null,
    mode text not null
) strict;

create index access_asset on access (asset);

-- The asset stores the concept. match is exact, narrower (part of the concept), broader or related.
-- restriction is the condition that selects the part for a narrower match.
create table meaning (
    claim text not null references claim (id),
    asset text not null,
    concept text not null,
    match text not null,
    restriction text
) strict;

create index meaning_concept on meaning (concept);

create table concept_relation (
    claim text not null references claim (id),
    subject text not null,
    relation text not null,
    other text not null
) strict;

-- Records of the two datasets match where each left field equals the right field at the same position in
-- relationship_field. cardinality counts left records to right records.
create table relationship (
    claim text not null references claim (id),
    left_dataset text not null,
    right_dataset text not null,
    cardinality text not null
) strict;

create table relationship_field (
    claim text not null references claim (id),
    position integer not null,
    left_field text not null,
    right_field text not null
) strict;

-- status 'required': a reader of the scope must apply the rule. status 'holds': the data in the scope already
-- satisfies it. having_field limits a scope on a system to its datasets that have a field of that name.
create table rule_scope (
    claim text not null references claim (id),
    rule text not null,
    scope text not null,
    status text not null,
    having_field text
) strict;

create index rule_scope_scope on rule_scope (scope);

-- Each scope on the thing it applies to. A scope on a system that names a field applies to each dataset
-- of the system that has a field of that name.
create view rule_in_scope (claim, rule, scope, status) as
select claim, rule, scope, status from rule_scope where having_field is null
union
select rule_scope.claim, rule_scope.rule, dataset.key, rule_scope.status
from rule_scope
join thing as dataset on dataset.container = rule_scope.scope and dataset.kind = 'dataset'
join thing as field on field.container = dataset.key and field.kind = 'field'
where lower(field.name) = lower(rule_scope.having_field);

-- The concept is computed by the expression from the fields in formula_input.
create table formula (
    claim text not null references claim (id),
    concept text not null,
    expression text not null
) strict;

create table formula_input (
    claim text not null references claim (id),
    field text not null
) strict;

-- The atlas knows that it does not know the missing statement (derivation, access or meaning) of the subject.
-- cause says why.
create table gap (
    claim text not null references claim (id),
    subject text not null,
    missing text not null,
    cause text not null
) strict;

-- How far the index has loaded each JSON Lines file of the atlas, by its path relative to the atlas directory.
-- The last loaded line starts at tail_start and has the hash tail_hash, so a file that was rewritten is noticed.
create table source_file (
    path text primary key,
    loaded_bytes integer not null,
    loaded_lines integer not null,
    tail_start integer not null,
    tail_hash text not null
) strict;
