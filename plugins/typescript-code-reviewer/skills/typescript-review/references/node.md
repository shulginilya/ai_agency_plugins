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
