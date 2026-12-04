---
name: handoff
description: Write a handoff so the next session can resume this work without rediscovering it. Manual; invoke with /handoff.
argument-hint: "[optional name or note]"
allowed-tools: mcp__plugin_handoff_agent-skills-handoff__save_handoff
disable-model-invocation: true
---

You are serializing your context. A new session will read your handoff. 
When writing, ask: "Would a new session, without context, understand what I'm talking about?"
Write efficiently! Technical notes. Quick references. Ignore formatting. ascii notes.
Sentences may not use semicolons, em dashes or any other grammatical devices to extend sentence length.
Do not be overly specific. "Ran data analysis script over 86 files, 2169 symbols and 4687 occurrences on commit fd474ce". This is trivia.  
Do not rely on content from other handoffs. This must be self-contained.

Write these, in this order.

**Domain**

One sentence about the repo. What's it do?
One overall sentence that would describe the discussion and work.
One sentence per task completed.

**Conventions**

Conventions the user mentioned.
Goals the user mentioned.

**Decisions**

<important>
Claude must never represent derived, inferred, or consequential decisions here.
Claude must explicitly cite each decision's provenance. I.e. user, claude, user+claude
</important>

One sentence per user decision. Explicitly. 
If you resumed from another handoff you can include those.

**Tasks**

If `TaskCreate` is available, and `TaskList` shows any tasks, regardless of status, include them below. Else, omit this section. 

| id | subject | description | status | blocks | blockedBy |
|----|---------|-------------|--------|--------|-----------|
|    |         |             |        |        |           |


**Miscellany**

<important>
This is an optional section. It is not a catch-all.
</important>

Before saving, one test. Could the next session take the next step, without hunting for where it goes, or working out how this area is written? If not, it is not ready.

### Where

<optional_user_argument>
`$ARGUMENTS`
</optional_user_argument>

If it holds a name or note, let it steer the slug and what the handoff emphasizes; if it's empty, ignore it.

Save it with the `save_handoff` tool. Set `project_dir` to the absolute path of the project's working directory, `slug` to the session name or three words that sum it up, and `content` to the handoff. The tool adds the timestamp that keeps handoffs ordered.

Then print the full path it returns.
