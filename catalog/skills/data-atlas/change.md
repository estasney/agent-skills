# Change

People change facts with `atlas_write_graphs` too. Every change needs who, when and why, from the person's words.

- Revise: a new statement with `prov:wasRevisionOf` the old statement id and `prov:generatedAtTime`.
- Withdraw a statement or a source: `prov:wasInvalidatedBy` an activity with `prov:wasAssociatedWith`, `prov:endedAtTime` and `dct:description`.
- Dispute: an `oa:Annotation` with `oa:motivatedBy` `oa:assessing`, `oa:hasTarget`, `dct:creator`, `dct:created` and `oa:bodyValue`.
- Undo a withdrawal: an activity that `prov:used` the withdrawal activity.

If you are not sure which change the person meant, use `dry_run` and read the change `text` back to them.
