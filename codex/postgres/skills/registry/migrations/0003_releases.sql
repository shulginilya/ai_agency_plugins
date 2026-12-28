-- Releases (#331): every plugin's built files, published by /postgres:seed from a clean default branch.
-- A release is one build of one plugin for one target. Its files are stored whole, so the files of every
-- release ever published can be read back, and an installer needs nothing but these two tables.

CREATE TABLE registry.release (
    id           bigserial PRIMARY KEY,
    plugin       text NOT NULL CHECK (plugin ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(plugin) <= 64),
    version      text NOT NULL CHECK (length(version) BETWEEN 1 AND 64),
    target       text NOT NULL CHECK (target ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(target) <= 64),
    source_commit text NOT NULL CHECK (source_commit ~ '^[0-9a-f]{40}$'),
    content_hash text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    -- where an install puts the build, as the target's install placements say (e.g. the bundle to ~/.claude/skills/{plugin})
    placements   jsonb NOT NULL CHECK (jsonb_typeof(placements) = 'array'),
    file_count   integer NOT NULL CHECK (file_count >= 0),
    published_at timestamptz NOT NULL DEFAULT now()
);

-- the newest release of a plugin is the one with the highest id
CREATE INDEX release_plugin ON registry.release (plugin, target, id);

CREATE TABLE registry.release_file (
    release    bigint NOT NULL REFERENCES registry.release (id) ON DELETE CASCADE,
    path       text NOT NULL CHECK (path <> '' AND length(path) <= 1024 AND path !~ '^/' AND path !~ '\\'
                                    AND path !~ '(^|/)\.\.?(/|$)' AND path !~ '//'),
    sha256     text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    executable boolean NOT NULL DEFAULT false,
    content    bytea NOT NULL,
    -- the same bytes as UTF-8 text, for reading and search; NULL for a file that is not text
    body       text,
    PRIMARY KEY (release, path)
);
