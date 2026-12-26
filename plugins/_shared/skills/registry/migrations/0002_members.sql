-- Members (#282): a role on a crew may have several, each with a specialty, skills and agents of its own.
-- What the registry holds is kept: each member on a crew gets a record with its role's skills and agents.

CREATE TABLE registry.member (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(name) <= 64),
    role        text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE ON UPDATE CASCADE,
    specialty   text NOT NULL DEFAULT 'general'
                CHECK (specialty ~ '^[a-z0-9]+(-[a-z0-9]+)*$' AND length(specialty) <= 64),
    description text CHECK (length(description) BETWEEN 1 AND 1024),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE registry.member_skill (
    member text NOT NULL REFERENCES registry.member (name) ON DELETE CASCADE ON UPDATE CASCADE,
    skill  text NOT NULL REFERENCES registry.skill (name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (member, skill)
);

CREATE TABLE registry.member_agent (
    member text NOT NULL REFERENCES registry.member (name) ON DELETE CASCADE ON UPDATE CASCADE,
    agent  text NOT NULL REFERENCES registry.agent (name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (member, agent)
);

CREATE INDEX member_role ON registry.member (role);
CREATE INDEX member_skill_skill ON registry.member_skill (skill);
CREATE INDEX member_agent_agent ON registry.member_agent (agent);

-- a member that fills different roles on different crews keeps the one named like it, else the first by name
INSERT INTO registry.member (name, role, description)
SELECT DISTINCT ON (filled.member) filled.member, filled.role, role.description
FROM registry.crew_role AS filled JOIN registry.role AS role ON role.name = filled.role
ORDER BY filled.member, filled.role <> filled.member, filled.role;

INSERT INTO registry.member_skill (member, skill)
SELECT member.name, uses.skill FROM registry.member AS member JOIN registry.role_skill AS uses ON uses.role = member.role;

INSERT INTO registry.member_agent (member, agent)
SELECT member.name, uses.agent FROM registry.member AS member JOIN registry.role_agent AS uses ON uses.role = member.role;

-- who fills each role on a crew, in place of crew_role, whose key allows one member per role. That table stays
-- as it was: a migration never drops anything.
CREATE TABLE registry.crew_member (
    crew   text NOT NULL REFERENCES registry.crew (name) ON DELETE CASCADE ON UPDATE CASCADE,
    role   text NOT NULL REFERENCES registry.role (name) ON DELETE CASCADE ON UPDATE CASCADE,
    member text NOT NULL REFERENCES registry.member (name) ON DELETE CASCADE ON UPDATE CASCADE,
    PRIMARY KEY (crew, role, member)
);

CREATE INDEX crew_member_role ON registry.crew_member (role);
CREATE INDEX crew_member_member ON registry.crew_member (member);

INSERT INTO registry.crew_member (crew, role, member) SELECT filled.crew, filled.role, filled.member FROM registry.crew_role AS filled;

COMMENT ON TABLE registry.crew_role IS 'No longer read or written: see registry.crew_member.';
