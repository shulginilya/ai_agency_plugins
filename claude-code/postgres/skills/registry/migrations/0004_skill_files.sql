-- Skill files (#336): a skill's content read by its name. Each row is one file under skills/<skill>/ in the newest
-- claude-code release of a plugin that ships the skill, for every skill the registry holds. A shared skill is
-- copied into each plugin that lists it, so the same file can come from several plugins.

CREATE VIEW registry.skill_file AS
SELECT s.name                                    AS skill,
       r.plugin                                  AS plugin,
       r.id                                      AS release,
       r.version                                 AS version,
       substr(f.path, length(s.name) + 9)        AS file,      -- the path inside the skill's folder
       f.path                                    AS path,      -- the path in the release
       f.sha256                                  AS sha256,
       f.executable                              AS executable,
       octet_length(f.content)                   AS bytes,
       f.body                                    AS body
FROM registry.release AS r
JOIN registry.release_file AS f ON f.release = r.id
JOIN registry.skill AS s ON left(f.path, length(s.name) + 8) = 'skills/' || s.name || '/'
WHERE r.id IN (SELECT DISTINCT ON (plugin) id FROM registry.release WHERE target = 'claude-code'
               ORDER BY plugin, id DESC);
