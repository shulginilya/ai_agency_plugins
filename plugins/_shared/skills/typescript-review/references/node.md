# Node.js pass

Load this when `ts_scope.py` tags a changed file `node`: it imports a Node
built-in (`node:fs`, `path`, `child_process`, ...), a server framework or a
database client, or it is a Next.js route handler, middleware or server
action. Server code is where a type mistake turns into a crash for every user,
or into a hole.

After this list, apply [node-best-practices.md](node-best-practices.md): the
Node.js Best Practices guide as review checks, each with the practice it comes
from.

## Async and errors

- **Floating promises.** An async call with no `await`, `.catch` or `void`
  and a reason: a rejection is unhandled, and since Node 15 an unhandled
  rejection crashes the process. Look for `forEach(async ...)`, event handlers
  that are `async`, and fire-and-forget calls in a request.
- **Express 4 and async handlers.** An `async (req, res) => {}` whose
  rejection is not passed to `next(err)`: the request hangs until it times
  out (Express 5 forwards it). Check the Express version in `package.json`.
- **Errors swallowed.** `catch {}` or `catch (e) { console.log(e) }` that
  then returns success; a `finally` that returns and discards the throw.
- **`catch (e)` assumed to be `Error`.** Libraries throw strings, objects and
  `AbortError`s; `e.message` is `undefined` and the log says nothing.
- **Missing timeouts.** An outbound `fetch`, database or queue call with no
  timeout or `AbortSignal.timeout(...)`: one slow dependency holds every
  request open.
- **EventEmitter `error`.** A stream, socket or emitter with no `'error'`
  listener throws and takes the process down on the first error event.

## Concurrency and the event loop

- **Read then write** with no lock, transaction or conditional update: two
  requests both read stock 1, both sell it.
- **Unbounded `Promise.all`** over user-sized input: 10,000 rows open 10,000
  connections. Batch or limit concurrency.
- **Sequential awaits in a loop** where the calls are independent: give the
  latency it adds at the expected size.
- **Blocking work in a request path:** `fs.readFileSync`, `crypto.pbkdf2Sync`,
  `zlib.*Sync`, a large `JSON.parse`, or a regex with nested quantifiers on
  user input (ReDoS) stalls every other request.
- **Streams without backpressure:** `readable.on('data', c => writable.write(c))`
  ignoring the return value buffers the whole file in memory. Use
  `stream/promises` `pipeline`.

## Input at the boundary

- **Typed but not validated.** `req.body`, `req.query`, `req.params`,
  headers, cookies, webhook payloads, queue messages and environment
  variables are typed by assertion only. `req.query.page` is
  `string | string[] | undefined`; `Number('abc')` is `NaN`;
  `parseInt('10abc')` is `10`.
- **Environment variables.** `process.env.PORT` is `string | undefined`;
  `Number(undefined)` is `NaN`, and `process.env.FLAG === 'false'` is truthy
  as a bare `if (process.env.FLAG)`. Validate them once at startup.
- **Prototype pollution.** Merging a parsed JSON body into an object with a
  recursive merge or `Object.assign` on nested keys: `__proto__` keys
  change every object.

## Injection and exposure

- **SQL / NoSQL injection.** A query built with a template string or `+` from
  input, `$where`, or a Mongo filter taken straight from `req.body`
  (`{ "password": { "$ne": "" } }`). Parameterize; validate filter shape.
- **Command injection.** `exec`/`execSync` with a template string; prefer
  `execFile`/`spawn` with an argument array.
- **Path traversal.** `path.join(root, req.params.file)` accepts `../`;
  resolve and check the result still starts with `root + path.sep`.
- **SSRF.** A server-side `fetch` to a user-supplied URL with no allow list,
  reaching internal hosts or cloud metadata (`169.254.169.254`).
- **Auth gaps.** A new route or server action with no authentication or no
  ownership check (`/orders/:id` returns any user's order).
- **Secrets in logs or responses.** Logging a whole request, token, or error
  object with config attached; returning `err.stack` to the client.

## Requests from other sites and services

- **A webhook trusted unverified.** A route that acts on a payment, repository or other provider event without checking the provider's signature, checks it against a body that was parsed and serialized again, or compares it with `===`. Failure: anyone who knows the URL can post a "payment succeeded" event; a re-serialized body makes real events fail the check. Verify the raw bytes with the provider's library, or an HMAC compared with `crypto.timingSafeEqual`. [Validating webhook deliveries](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries) (GitHub's, as the example; follow the provider's own)
- **Any origin allowed with credentials.** CORS that echoes the request's `Origin` (`origin: true` in the `cors` package, or copying the header) or matches it loosely (`endsWith('example.com')` also matches `evilexample.com`), together with `Access-Control-Allow-Credentials: true`. Failure: a page on an allowed origin reads the signed-in user's data with their cookies. The browser sends the cookie from any site only when it is `SameSite=None` (some browsers also when it sets none); with `Lax` or `Strict` only same-site origins get it, so name the one that could be hostile, such as another subdomain. `*` on public data without credentials is not a finding, and with credentials the browser blocks the response: a broken feature, not a leak. [CORS](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/CORS)
- **A cookie-authenticated write that another site can send.** A state-changing route that trusts the session cookie, with no CSRF token or `Origin`/`Sec-Fetch-Site` check, where another site can make the browser send it: the cookie is `SameSite=None` or sets no `SameSite`, or the change happens on `GET`, which `Lax` still allows. A form post or a `text/plain` request needs no preflight. Failure: visiting another page changes the user's email or places an order. A Server Action (POST only, with a built-in `Origin` check), authentication by an `Authorization` header, an app-wide CSRF middleware that covers the route, a route that rejects every content type but `application/json` and allows no other origin, or a `SameSite=Lax` or `Strict` cookie with no write on `GET` is not a finding. [CSRF prevention](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)

- **`trust proxy` missing behind a proxy.** An Express app deployed behind a reverse proxy or load balancer (the Dockerfile, compose, ingress or platform config in the change shows one) that reads `req.ip`, `req.protocol`, `req.secure` or `req.hostname` (a per-IP rate limiter, an http-to-https redirect, an audit log) with no `trust proxy` setting. Failure: Express reports the proxy's address and protocol, so every user shares one rate-limit bucket and one abuser locks everyone out, the log names no client, and a redirect to https can loop behind a proxy that ends TLS (our reading). An app that clients reach directly is not a finding, and another framework has its own setting (`trustProxy` in Fastify): check that. [Express behind proxies](https://expressjs.com/en/guide/behind-proxies.html)
- **A `trust proxy` setting that trusts what the client sends.** `app.set('trust proxy', true)`, or a hop count larger than the real number of proxies, where a client can reach the app without passing the last proxy (a published port, a second path), or where the proxies append to `X-Forwarded-For` rather than overwrite it (nginx's `$proxy_add_x_forwarded_for` appends, so the client's own value stays at the front). Failure: the client sends its own `X-Forwarded-For`, `X-Forwarded-Host` and `X-Forwarded-Proto`, so it picks its IP: a per-IP rate limit or an IP allow list is bypassed and the log can be forged. A **major** on a login route or an allow list, else a **minor**. `true` where the last proxy overwrites those headers and nothing bypasses it, and a hop count or address that matches the real proxies, are not findings. [Express behind proxies](https://expressjs.com/en/guide/behind-proxies.html)

## Dependencies and publishing

Apply this section when the changed paths include `package.json`, a lockfile, `.npmrc` or a CI workflow
(all changed paths, not only the files the TypeScript scope lists).

- **A dependency installed from git, a URL or a tarball.** A `package.json` entry whose version is `github:user/repo`, `git+https://...` or an `https://...tgz` URL, with a branch or tag rather than a full commit SHA. Failure: the lockfile records the commit it resolved, but the next lock update (`npm update`, a regenerated lockfile) pulls whatever the ref points to then, with none of the registry's immutability, and npm runs a git dependency's `prepare` script. npm 12 blocks git and URL dependencies unless `allow-git` or `allow-remote` allows them, so report one added where `allow-git` or `allow-remote` is `root` or `all`, whether set in this change or already in `.npmrc`, a CI or Dockerfile install command (`--allow-git=`) or an `npm_config_allow_git` or `npm_config_allow_remote` variable; npm 11 and earlier block nothing. A ref pinned to a full commit SHA, and a `file:` or `workspace:` link to a package in the same repository, are not findings. [npm scripts](https://docs.npmjs.com/cli/v11/using-npm/scripts) [npm ci](https://docs.npmjs.com/cli/v12/commands/npm-ci)
- **An install script that runs on someone else's machine.** Decide the npm major first (`packageManager`, `engines.npm`, the CI image). On npm 12 and later a dependency's install scripts are blocked unless the root `allowScripts` policy approves them, so report a package newly approved in `allowScripts` (a `true` entry; a `false` denial is not a finding), a use of `dangerously-allow-all-scripts`, or an `ignore-scripts` that is removed; a dependency with `hasInstallScript` and no entry is blocked with a warning and is not a finding. On npm 11 and earlier, report a new lockfile entry with `"hasInstallScript": true` for a dependency in a project with neither `ignore-scripts` nor an `allowScripts` policy. Either way, report a `preinstall`, `install` or `postinstall` script in a package the project publishes. Failure: a dependency's script runs its code with the developer's and CI's environment and tokens at every install, and a published package's script runs on every consumer's install; npm says the only valid use is compilation that must happen on the target architecture, and to build in `prepare` otherwise. A native-build package the project already uses, and an application's own private `postinstall` (such as generating a client), are not findings. [npm scripts](https://docs.npmjs.com/cli/v11/using-npm/scripts) [npm ci](https://docs.npmjs.com/cli/v12/commands/npm-ci)
- **A publish with no provenance.** A GitHub Actions or GitLab CI job that runs `npm publish` for a public package with no `--provenance`, no `provenance=true` in `.npmrc` or `publishConfig`, and no trusted publishing; or `--provenance` in a GitHub job with no `permissions: id-token: write`. Failure: the first leaves consumers unable to verify where and how the package was built (`npm audit signatures` shows no attestation), and a leaked publish token can publish a build from anywhere; the second makes the publish step fail. Trusted publishing (it adds provenance itself), a private package or registry, a private source repository, a self-hosted runner, and a CI provider npm does not support are not findings, because npm cannot give them provenance. A **minor**. [Provenance](https://docs.npmjs.com/generating-provenance-statements)

## Containers and health

Apply this section when the changed paths include a `Dockerfile`, a compose file or a deploy manifest
(all changed paths, not only the files the TypeScript scope lists).

- **A health check that cannot succeed.** A `HEALTHCHECK CMD curl ...` (or `wget`) in a Dockerfile whose final stage base image does not have that tool (`curl` is not in the `node` `-slim` and `-alpine` variants; check the image), or a check on a port or path the server does not serve. Failure: the command fails every time, so the container is `unhealthy` from the start, and anything that acts on health (compose `depends_on: condition: service_healthy`, Swarm) never proceeds or keeps replacing it. A check run with Node itself (`node -e` with `fetch`) or with a tool the image has is not a finding. [HEALTHCHECK](https://docs.docker.com/reference/dockerfile/#healthcheck)
- **No health signal for a new service.** A new Kubernetes Deployment for a Node server with no `readinessProbe` (a Dockerfile `HEALTHCHECK` does not count: Kubernetes ignores it); or, in compose, a service that another service `depends_on` without `condition: service_healthy` (a `HEALTHCHECK` alone does not hold back the dependent, and `service_healthy` needs one on the service it waits for), or a Swarm service with no `HEALTHCHECK`. Failure: Kubernetes sends traffic as soon as the container starts, before the server listens, and keeps sending it to a process stuck in a loop, while a pod that fails its readiness probe gets none; in compose the dependent starts before the service answers. A **minor**. A load balancer target group or platform setting that does the check elsewhere, and a worker with no inbound traffic, are not findings. [Probes](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)

## Resources and lifecycle

- A database connection, file handle or lock acquired without a `finally`
  (or `using`) that releases it on the error path: the pool drains after N
  failures.
- A module-level cache, map or listener that grows per request and is never
  pruned.
- A new server or worker with no graceful shutdown on `SIGTERM`: in-flight
  requests or jobs are cut off on every deploy.

## Modules and runtime

- ESM/CJS mismatches the types do not catch: `"type": "module"` with
  `require`, a relative import with no `.js` extension under `NodeNext`,
  `__dirname` in ESM, a CommonJS default export imported as a named one.
- A Node API newer than the `engines.node` version or the runtime in the
  Dockerfile or CI.
- **TypeScript that Node runs directly.** A script, Dockerfile or CI step that runs `node file.ts` (type stripping, on by default from Node 22.18 and 23.6) while the code uses an `enum`, a `namespace` with values, parameter properties, import aliases or decorators; imports through tsconfig `paths` or without the file extension; imports a type without `import type`; loads `.tsx`; or imports `.ts` from a package installed in `node_modules` (not a symlinked workspace package). Failure: `tsc` passes and Node stops at start with a syntax or module error; name the file and line. Code that is compiled first, or run through `tsx` or a bundler, is not a finding, nor are enums run with `--experimental-transform-types` on Node 25 or earlier. That flag is gone on 26 or later, so there the same command is a finding. `erasableSyntaxOnly` and `verbatimModuleSyntax` make `tsc` catch some of it. [Type stripping](https://nodejs.org/api/typescript.html)

## Reporting

Name the request or event and what the server does: "a `POST /upload` whose
stream errors mid-file leaves the `fs.createWriteStream` at `upload.ts:40`
open with no `'error'` listener, so the process exits and drops every
in-flight request."
