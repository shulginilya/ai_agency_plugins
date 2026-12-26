-- The registry (#254): skills, agents, roles and crews, and the links between them.
-- Every name follows the Agent Skills naming rule, as the JSON Schemas in ../schemas do:
-- lowercase letters, digits and single hyphens, 1 to 64 characters.

CREATE TABLE registry.skill (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(name) <= 64),
    description text NOT NULL CHECK (length(description) BETWEEN 1 AND 1024),
    license     text CHECK (length(license) BETWEEN 1 AND 64),
    version     text CHECK (length(version) BETWEEN 1 AND 64),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE registry.agent (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(name) <= 64),
    description text NOT NULL CHECK (length(description) BETWEEN 1 AND 1024),
    model       text CHECK (length(model) BETWEEN 1 AND 64),
    tools       text[] NOT NULL DEFAULT '{}',
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE registry.role (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(name) <= 64),
    title       text NOT NULL CHECK (length(title) BETWEEN 1 AND 128),
    description text CHECK (length(description) BETWEEN 1 AND 1024),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE registry.crew (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(name) <= 64),
    description text CHECK (length(description) BETWEEN 1 AND 1024),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- which member (a plugin) fills each role on a crew
CREATE TABLE registry.crew_role (
    crew   text NOT NULL REFERENCES registry.crew (name) ON DELETE CASCADE ON UPDATE CASCADE,
    role   text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE ON UPDATE CASCADE,
    member text NOT NULL CHECK (member ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(member) <= 64),
    PRIMARY KEY (crew, role)
);

CREATE TABLE registry.role_skill (
    role  text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE ON UPDATE CASCADE,
    skill text NOT NULL REFERENCES registry.skill (name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (role, skill)
);

CREATE TABLE registry.role_agent (
    role  text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE ON UPDATE CASCADE,
    agent text NOT NULL REFERENCES registry.agent (name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (role, agent)
);

CREATE INDEX role_skill_skill ON registry.role_skill (skill);
CREATE INDEX role_agent_agent ON registry.role_agent (agent);
CREATE INDEX crew_role_role ON registry.crew_role (role);
