"""v21 -- the agents (stage 6): teams, hand-offs, retries and one-task permissions.

`agent_runs` gains:
  * kind              -- single (one agent on one job), team (JARVIS Core splitting
                         a job between agents), step (one agent's part of a team
                         job) or handoff (one agent asking another for help).
  * parent_id         -- the team or agent run this one works for.
  * attempt           -- 1, or 2 after a retry (a failed try, or a restart).
  * extra_permissions -- what the owner allowed for this one run only (JSON list);
                         it ends with the run.
  * plan              -- a team's steps, which agent does each, and what each
                         waits for (JSON), so a team survives a restart.

The old helper agents are folded into the six the owner chose: coder became
Developer, researcher Research, files and system Computer, planner, comms and
meeting Manager, and general JARVIS Core. Their past runs are renamed to match,
so each agent's record covers its whole history.

Never edit a migration that has shipped -- add a new one.
"""
from __future__ import annotations

from typing import List

V21: List[str] = [
    "ALTER TABLE agent_runs ADD COLUMN kind TEXT NOT NULL DEFAULT 'single'",
    "ALTER TABLE agent_runs ADD COLUMN parent_id TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE agent_runs ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE agent_runs ADD COLUMN extra_permissions TEXT NOT NULL DEFAULT '[]'",
    "ALTER TABLE agent_runs ADD COLUMN plan TEXT NOT NULL DEFAULT ''",
    "CREATE INDEX IF NOT EXISTS idx_agent_runs_parent ON agent_runs(parent_id)",
    "UPDATE agent_runs SET agent = 'developer' WHERE agent = 'coder'",
    "UPDATE agent_runs SET agent = 'research' WHERE agent = 'researcher'",
    "UPDATE agent_runs SET agent = 'computer' WHERE agent IN ('files', 'system')",
    "UPDATE agent_runs SET agent = 'manager' WHERE agent IN ('planner', 'comms', 'meeting')",
    "UPDATE agent_runs SET agent = 'core' WHERE agent = 'general'",
]
