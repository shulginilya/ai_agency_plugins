# Node.js practices

Load this for every project `stack.py` reports: it is a Node.js project. Each
practice says what to do, why, and how to check it in the code you wrote.
Judge against the Node.js version the repo declares (`stack.py` prints it):
use what that version has, and nothing newer.

## Runtime and dependencies

- **Prefer what Node.js has built in to a new dependency.** `fetch`,
  `AbortController`, `structuredClone`, `node:test`, `fs/promises`,
  `crypto.randomUUID`, `util.parseArgs`, `--env-file`, `--watch`. Why: every
  dependency is supply-chain risk and upgrade work. Check: `package.json` gains
  no dependency for something the declared Node.js version does.
- **Import built-ins with the `node:` prefix.** Why: it can't be shadowed by a
  package of the same name, and it says at a glance what is a built-in.
  Check: new imports of `fs`, `path`, `crypto` and the rest read `node:fs` and
  so on, unless the file's style differs.
- **Add a dependency only with the package manager, and commit the lockfile.**
  Pin it the way the repo pins (exact or caret). Why: a hand-edited
  `package.json` or a missing lockfile change gives every machine a different
  tree. Check: `git diff` shows the lockfile change next to the `package.json`
  one, made by the manager `stack.py` reports.
- **Vet a new dependency before adding it.** Maintained, widely used, no
  install scripts it doesn't need, a licence the project can ship. Why:
  typosquats and abandoned packages are the usual way in. Check: you can name
  why this package and not a built-in or an existing dependency.

## Async and errors

- **Use `async`/`await` end to end; never mix it with callbacks.** Wrap a
  callback API with `util.promisify` or use its promise version. Why: a throw
  inside a callback escapes every `try`. Check: no new callback-style call
  in async code.
- **Await or return every promise.** No floating promises, and no `async`
  function passed where a sync callback is expected (`forEach`, an event
  emitter without error handling). Why: a rejected floating promise is an
  unhandled rejection, which exits the process on current Node.js. Check: each
  promise you create is awaited, returned, or explicitly handled with
  `.catch`; the lint rule for floating promises, if present, is clean.
- **Run independent work concurrently, and bound it.** `Promise.all` for a
  few independent calls, a concurrency limit for a list of unknown length.
  Why: sequential awaits multiply latency; unbounded `Promise.all` over
  thousands of items exhausts sockets or memory. Check: awaits in a loop are
  either dependent or batched; a `Promise.all` over input data has a bound.
- **Throw `Error` objects (or subclasses) only, with a `cause`.** `new
  AppError("not found", {cause})`. Why: a thrown string has no stack and breaks
  `instanceof` handling. Check: no `throw "..."` or `reject(msg)`; rethrows
  pass `{cause}`.
- **Tell operational errors from programmer errors.** Handle the expected
  ones (not found, invalid input, timeout) where they happen; let bugs reach
  one central handler that logs and fails. Why: catching a `TypeError` and
  carrying on hides a bug as success. Check: each `catch` you wrote handles a
  named, expected failure and rethrows the rest.
- **Give every outbound call a timeout and pass cancellation on.** Use
  `AbortSignal.timeout(ms)` with `fetch`, and accept a `signal` in your own
  long-running functions. Why: a hung dependency holds the request, its memory
  and its socket forever. Check: every network or database call you added has
  a timeout.

## Input, secrets and security

- **Validate input at the edge with a schema, and reject unknown fields.**
  Why: unvalidated input is the start of injection, prototype pollution and
  crashes on bad types. Check: every route, handler or CLI argument you added
  parses its input first, with a test for invalid input.
- **Never build SQL, shell commands or paths from input by concatenation.**
  Use parameterised queries, `execFile`/`spawn` with an argument array (never
  `exec` with a string), and resolve paths then check they stay under the
  allowed root. Why: injection and path traversal. Check: no template string
  reaches a query, a shell or `fs` with request data in it.
- **Read config and secrets from the environment, validated at start-up.**
  Never commit a secret, log one, or send one to the client. Why: a missing
  variable should fail at boot, not on the first request; a logged token is a
  leaked token. Check: new config is read once in the config module and
  parsed; `git diff` holds no key, token or password.
- **Don't block the event loop.** No sync `fs`, `crypto` or `child_process`
  calls on a request path, no unbounded loops or regexes on input
  (catastrophic backtracking), no large `JSON.parse` in the hot path. Why: one
  slow request stalls every other request. Check: new code on request paths uses
  async APIs; regexes run on input are linear.

## Services in production

- **Log structured JSON through the repo's logger, with context.** Use a
  request ID, and keep the levels meaningful. No `console.log` in a service.
  Why: free text can't be queried, and a missing request ID makes a trace
  impossible. Check: new log lines go through the logger and carry the
  identifiers the neighbouring code carries.
- **Shut down gracefully.** On `SIGTERM`, stop accepting work, finish what is
  in flight within a deadline, close pools, then exit. Why: platforms send
  `SIGTERM` on every deploy; an abrupt exit drops requests and corrupts jobs.
  Check: a server or worker you added registers on a shutdown path the
  entry point already has, or adds one.
- **Stream large payloads instead of buffering them.** Use
  `stream/promises.pipeline` for files and responses. Why: buffering a large
  upload or export holds it all in memory, per request. Check: file and
  export code you wrote doesn't read the whole payload into memory.

## Testing

- **Test through the public interface, with real I/O at the edges where it is
  cheap.** A route test sends an HTTP request to the app; a repository test
  runs against a real or in-memory database. Why: tests of internals break on
  refactors and miss wiring bugs. Check: new tests call what users or callers
  call.
- **Make tests independent and deterministic.** No shared mutable state
  between tests, fake timers or injected clocks for time, seeded randomness,
  no real network. Why: order-dependent and flaky tests stop being believed.
  Check: each new test passes alone and in any order.
- **Test the unhappy paths.** Invalid input, a dependency that times out or
  fails, an empty result, the maximum size. Why: the happy path is the one
  that already works. Check: every error branch you wrote has a test that
  reaches it.
