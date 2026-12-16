# Change

Every change needs who, when and why, from the person's words. Record their words with `atlas_read_words` first, then quote them.

- Revise: fill the form again with `revises` set to the old statement id and `said_at`.
- Withdraw a statement: `atlas_comment` with kind `withdraw`, `target` (the statement id), `text` (the reason), `said_by` and `said_at`.
- Dispute: `atlas_comment` with kind `dispute`, `target`, `text`, `said_by` and `said_at`.
