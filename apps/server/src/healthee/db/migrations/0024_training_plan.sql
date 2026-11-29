-- 0024_training_plan — the plan the owner is following, and what it said before it changed.
--
-- ## Why these tables exist
--
-- The coach can talk about training but has nowhere to put a plan: every conversation
-- re-invents the week. A plan is durable, dated, and edited over time, so it gets rows
-- rather than a paragraph in a transcript. Three tables: the plan, its sessions, and the
-- history of each session.
--
-- ## Replacing a plan archives it, nothing is deleted
--
-- A new plan does not overwrite the old one. The old row becomes `status = 'archived'`
-- with `archived_at` set, and the new one is `active`. The partial unique index on
-- `(user_id) WHERE status = 'active'` is what makes "one active plan per owner" a fact
-- the database enforces rather than a promise a write path has to keep: two requests
-- racing to create a plan cannot both win, whatever SQL anyone writes later.
--
-- ## ⛔ A session's `status` is only ever what the owner said
--
-- `status` is planned | done | skipped | modified. This app does not observe whether
-- somebody did a thing, and a status the data inferred would be exactly the completion
-- claim the product refuses to make. A recorded workout on the same day is reported
-- ALONGSIDE the session as evidence, and is never written into `status`. The owner
-- marks it done; the strap can only be shown next to that.
--
-- ## Revisions keep what was originally planned
--
-- `training_session_revision` holds the pre-change snapshot of a session row, so a
-- swapped or edited session still shows what was planned before. It is append-only: a
-- revision is written when a session changes and is never updated or removed.
--
-- ## Two deliberate shapes
--
-- `session_type` is spelled out rather than `type` because a top-level `type` parameter
-- in the Python layer would shadow the builtin. The JSON key the tools speak is `type`;
-- the mismatch is deliberate, not drift.
--
-- `blocks` is JSONB and not a child table. A block is a leaf of one session and is never
-- queried across sessions, so a table would buy joins and nothing else. Validation lives
-- in the pydantic model at the boundary (standards section 2), not in a CHECK, so the
-- shape can grow without a migration.
--
-- Replay-safe; `migrate._apply_one` runs the file plus its ledger row in ONE transaction.

CREATE TABLE IF NOT EXISTS training_plan (
  id           BIGSERIAL    PRIMARY KEY,
  user_id      UUID         NOT NULL REFERENCES app_user(id)
                              ON UPDATE CASCADE ON DELETE CASCADE,
  -- The owner's goal for the plan, in their words.
  goal         TEXT         NOT NULL,
  -- NULL is a real answer: a plan can be open-ended.
  target_date  DATE,
  -- active | archived. Replacing a plan archives it; see the header.
  status       TEXT         NOT NULL DEFAULT 'active',
  created_at   TIMESTAMPTZ  NOT NULL DEFAULT now(),
  archived_at  TIMESTAMPTZ
);

-- One active plan per owner, as a database fact.
CREATE UNIQUE INDEX IF NOT EXISTS training_plan_one_active_idx
  ON training_plan (user_id) WHERE status = 'active';
CREATE INDEX IF NOT EXISTS training_plan_user_idx ON training_plan (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS training_session (
  id            BIGSERIAL    PRIMARY KEY,
  plan_id       BIGINT       NOT NULL REFERENCES training_plan(id) ON DELETE CASCADE,
  user_id       UUID         NOT NULL REFERENCES app_user(id)
                               ON UPDATE CASCADE ON DELETE CASCADE,
  day           DATE         NOT NULL,
  -- The JSON key is `type`; see the header for why the column is not.
  session_type  TEXT         NOT NULL,
  -- Leaves of this one session. Validated by the pydantic model, not by a CHECK.
  blocks        JSONB        NOT NULL DEFAULT '[]'::jsonb,
  hr_cap_bpm    INTEGER,
  notes         TEXT,
  -- planned | done | skipped | modified. ONLY ever what the owner said.
  status        TEXT         NOT NULL DEFAULT 'planned',
  created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
  updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);

-- One session per day per plan: planning the same day again is an edit, not a second row.
CREATE UNIQUE INDEX IF NOT EXISTS training_session_day_idx ON training_session (plan_id, day);
CREATE INDEX IF NOT EXISTS training_session_user_idx ON training_session (user_id, day);

CREATE TABLE IF NOT EXISTS training_session_revision (
  id           BIGSERIAL    PRIMARY KEY,
  session_id   BIGINT       NOT NULL REFERENCES training_session(id) ON DELETE CASCADE,
  user_id      UUID         NOT NULL REFERENCES app_user(id)
                               ON UPDATE CASCADE ON DELETE CASCADE,
  -- The whole session row as it stood BEFORE the change.
  snapshot     JSONB        NOT NULL,
  reason       TEXT,
  recorded_at  TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS training_session_revision_idx
  ON training_session_revision (user_id, session_id, recorded_at DESC);

ALTER TABLE training_plan ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS training_plan_tenant ON training_plan;
CREATE POLICY training_plan_tenant ON training_plan FOR ALL
  USING      (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid)
  WITH CHECK (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid);

ALTER TABLE training_session ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS training_session_tenant ON training_session;
CREATE POLICY training_session_tenant ON training_session FOR ALL
  USING      (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid)
  WITH CHECK (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid);

ALTER TABLE training_session_revision ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS training_session_revision_tenant ON training_session_revision;
CREATE POLICY training_session_revision_tenant ON training_session_revision FOR ALL
  USING      (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid)
  WITH CHECK (user_id = NULLIF(current_setting('healthee.user_id', true), '')::uuid);
