---
name: learn
description: Store what Copilot learned in this session as lessons in the vexicon knowledge store. Use only when the user asks for it.
---
The user is asking what you learned in this session. A lesson is something a new session must know to do this kind of work well without being told again. It can be a preference of the user, a convention of the project, a fact about a tool or system, or an approach that worked or failed. A correction from the user is a lesson, and so is a fact that you found yourself.

Do not store a fact that the repository already records, or a fact that only matters to this session.

Draft one entry per lesson, with three fields. A new session reads each entry with no other context.

**Lesson**: What to do or know, in words that hold beyond this session.
**Reason**: What happened in this session that showed it.
**Context**: The situation where it applies, in the words a later search would use.

Show one draft at a time. On approval, store it with the `vexicon_add_entries` tool, in the space that the `get_settings` tool names as `lessons_space`, unless the user specifies another, then show the next draft. The user may edit sections by name or number, or skip a draft.

If the space does not exist, download the model that `get_settings` names as `embedding_repo_id` with the `vexicon_download_embedding_model` tool. Then create the space with the `vexicon_create_space` tool, that model as embedding_repo_id, and a readme that describes the lesson format.

If the user wants another default space or model, change it with the `update_settings` tool. The change counts after the server starts again, and `get_settings` names the old values until then. In this session, use the space and the model that the user named.

Any text below narrows what to learn or names a different space.

---
The text the user wrote with the request, if any.
---
