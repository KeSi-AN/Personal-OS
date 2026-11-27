-- 0011: what each project's own docs say (projects/docs.py), read when you sync projects.
-- A compact outline per file, not a copy: the opening of a README, CLAUDE.md or AGENTS.md
-- ("about"), and the headings and items of plans, backlogs and roadmaps ("plan"). A file is
-- read again only when its hash changes. Deleted with the project.

CREATE TABLE project_docs (
    project_id TEXT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    path       TEXT NOT NULL,                  -- relative to the project's folder
    kind       TEXT NOT NULL CHECK (kind IN ('about', 'plan')),
    hash       TEXT NOT NULL,
    outline    TEXT NOT NULL,
    modified   INTEGER NOT NULL,               -- the file's own last change (ms)
    read_at    INTEGER NOT NULL,
    PRIMARY KEY (project_id, path)
) STRICT;
