-- The registry's first tables: skills, agents, roles, crews and the links between them.
-- Every name is qualified with registry., and nothing outside that schema is touched.
-- An applied migration is never edited: add the next numbered file instead.

CREATE SCHEMA IF NOT EXISTS registry;

CREATE TABLE IF NOT EXISTS registry.skill (
    plugin text NOT NULL,
    name text NOT NULL,
    version text NOT NULL,
    description text NOT NULL,
    license text,
    body text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plugin, name)
);

CREATE TABLE IF NOT EXISTS registry.agent (
    plugin text NOT NULL,
    name text NOT NULL,
    description text NOT NULL,
    model text,
    tools text[] NOT NULL DEFAULT '{}',
    body text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plugin, name)
);

CREATE TABLE IF NOT EXISTS registry.role (
    name text PRIMARY KEY,
    title text NOT NULL,
    description text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS registry.crew (
    name text PRIMARY KEY,
    title text NOT NULL,
    description text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS registry.crew_role (
    crew text NOT NULL REFERENCES registry.crew (name) ON DELETE CASCADE,
    role text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE,
    member text NOT NULL,
    PRIMARY KEY (crew, role)
);

CREATE TABLE IF NOT EXISTS registry.role_skill (
    role text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE,
    skill_plugin text NOT NULL,
    skill_name text NOT NULL,
    PRIMARY KEY (role, skill_plugin, skill_name),
    FOREIGN KEY (skill_plugin, skill_name) REFERENCES registry.skill (plugin, name) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS registry.role_agent (
    role text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE,
    agent_plugin text NOT NULL,
    agent_name text NOT NULL,
    PRIMARY KEY (role, agent_plugin, agent_name),
    FOREIGN KEY (agent_plugin, agent_name) REFERENCES registry.agent (plugin, name) ON DELETE CASCADE
);
