# Bug classes in the TypeScript stack

Symptom to mechanism to first probe, per area. Find the area, find the row
whose symptom matches, run its probe before forming a theory. A row is a
starting point, not a diagnosis: prove the mechanism before fixing it.

## Node.js

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| The process exits with `ERR_UNHANDLED_REJECTION`, or work silently never finishes | A promise nobody awaits or catches: a missing `await`, a `forEach` with an async callback, a fire-and-forget call | Search the path for async calls without `await` and for `.forEach(async`; run with `--trace-uncaught` and read the first frame |
| A request hangs until the client times out | A response never sent on one branch, a stream never ended, or an outbound call with no timeout | Read every return path of the handler for one that never responds; check each `fetch` or client call has an `AbortSignal.timeout` |
| `ERR_REQUIRE_ESM`, `Cannot use import statement outside a module`, or `exports is not defined` | ESM and CommonJS mixed: `"type"` in package.json, the file extension and the tsconfig `module` setting disagree | Compare `"type"` in package.json, the file's extension and tsconfig `module`/`moduleResolution`; run the built file with `node` directly |
| Memory grows until the process is killed | A cache, listener or timer kept in module state with no bound or cleanup | Take two heap snapshots (`--inspect`) under load and compare retained sizes; look for `Map`s and `on(` without a removal |
| The event loop stalls and every request gets slow at once | Synchronous CPU work or sync I/O (`readFileSync`, a large `JSON.parse`, a regex with catastrophic backtracking) on the request path | Measure with `perf_hooks.monitorEventLoopDelay`; profile with `--cpu-prof` and find the long synchronous frame |
| A variable is `undefined` in production but set locally | Configuration read at import time before the environment was loaded, or a name that differs between environments | Print the variable names the process sees with `node -e "console.log(Object.keys(process.env))"` in the same environment (names only, never values); check the import order of the config module |

## TypeScript

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| A value typed as `string` is `undefined` at runtime | An unchecked boundary: `JSON.parse`, `fetch().json()`, a cast or `as`, an indexed access without `noUncheckedIndexedAccess` | Trace the value back to where it entered the program and look for an `as` or a missing schema parse |
| Tests pass but `tsc` fails, or the other way round | The test runner strips types without checking them, or it reads a different tsconfig than the typecheck | Run the typecheck `stack.py` printed on its own; compare the `include` and `extends` of each tsconfig |
| An import resolves in the editor but fails at runtime | `paths` aliases the compiler knows and the runtime or bundler doesn't, or a missing `.js` extension under `NodeNext` | Check `paths` in tsconfig against the bundler or `node` resolution; build and run the output |
| An exhaustive `switch` misses a new case without an error | No `never` check in the default branch, or a union widened to `string` somewhere upstream | Read the default branch for a `never` check; without one the typecheck can't catch a new case. Follow the union's type back to where it widens |
| A type error points at a library's `.d.ts` after an upgrade | Two copies of the same package with different type versions, or `@types` that don't match the library version | List the installed copies (`npm ls <pkg>` or `pnpm why <pkg>`) and compare the `@types` version |

## React

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| The UI shows an old value after an update | State mutated in place (`push`, `sort`, assigning a field), so React sees the same reference and skips the render | Search the update for mutation of state or props: `push`, `sort`, `splice` or a field assignment on a value that came from state |
| A list item keeps the wrong input or state after a reorder or delete | Keys from the array index or not stable across renders | Read the `key` on the mapped element; reorder the list in the running app with React DevTools open and watch which component instance keeps the state |
| An effect runs in a loop, or reads a stale value | A dependency that is a new object or function each render, or one missing from the dependency array | Record a render with the React DevTools Profiler and read why each render happened; read where each dependency is created, and look for an `eslint-disable` on `exhaustive-deps` |
| `Cannot update a component while rendering a different component`, or too many re-renders | `setState` called during render instead of in an event or effect | Find the `set` call that runs in the render body or in a prop passed as `onX={f()}` |
| A test sees the old UI after an action | The assertion ran before the update: no `await` on `findBy` or `userEvent`, or an update outside `act` | Read the `act` warning in the test output; check that the assertion uses `await findBy` and that each `userEvent` call is awaited |

## Next.js

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| `Hydration failed` or text content mismatch | Server and client render differently: `Date.now()`, `Math.random()`, `window` or locale read during render, or invalid HTML nesting | Read the diff in the error overlay; search the component for time, randomness, browser globals and `<p>` or `<a>` nesting |
| A page shows stale data after a mutation | The data is cached (`"use cache"`, a fetch cache or the router cache) and the mutation didn't invalidate its tag or path | Find the cache tag on the read and the `updateTag`, `revalidateTag` or `refresh` call in the Server Action |
| `You're importing a component that needs useState` or a server-only module in the client bundle | A `"use client"` boundary missing, or placed so a server module is imported from client code | Follow the import chain from the `"use client"` file; check `server-only` imports |
| A Server Action or route works locally but fails as unauthorised or not found in production | The action relies on a check in `proxy.ts` or the layout that a direct POST skips, or a matcher that excludes the path | Call the action directly with no session and read where it should reject; read the `proxy.ts` matcher |
| `redirect()` is ignored or logged as an error | `redirect` or `notFound` called inside a `try` whose `catch` swallows the thrown control-flow error | Search for `redirect(` and `notFound(` inside `try` blocks |
| An `await params` or `cookies()` error after an upgrade | Request APIs are async on 15 and later; synchronous access was removed in 16 | Check the Next.js version from `stack.py` and search for `params.` without `await` |

## Vercel

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| Works with `next dev` or locally, fails only on Vercel | An environment variable missing in that environment, or set after the last deploy without a redeploy | `vercel env ls` for the environment; compare with the deployment's creation time |
| A function ends with `FUNCTION_INVOCATION_TIMEOUT` | Work longer than `maxDuration`, or an outbound call with no timeout waiting on a slow dependency | Read the function's duration in the logs and its `maxDuration`; check outbound calls for timeouts |
| Data leaks between requests, or a counter jumps | Module-level state shared by concurrent requests on the same Fluid compute instance | Search for mutable module-level variables written per request |
| Work after the response (logs, analytics, a write) sometimes doesn't happen | The function was frozen after the response: the work wasn't passed to `after()` or `waitUntil` | Find work started after the response is returned without `after` or `waitUntil` |
| A cron job runs twice, never, or fails with 401 | Crons run only on production, overlapping runs aren't guarded, or the `CRON_SECRET` Bearer check rejects the call | Read the cron's logs on production; check the handler for the `Authorization` check and an idempotency key |
| Too many database connections under load | A new client per invocation, or idle clients not released before the instance suspends | Look for client creation inside the handler; check for `attachDatabasePool` or a pooled driver |

## eve

| Symptom | Mechanism | First probe |
| --- | --- | --- |
| A tool or skill is never used, or the wrong one is | Its description doesn't say when to use it, or two descriptions overlap | Read the descriptions of the candidates side by side; run `eve info` to see what was discovered |
| A file under `agent/` isn't picked up | The path doesn't follow the discovery layout, so the name it would get doesn't exist | Run `eve info` and compare its list with the files on disk |
| A tool result breaks the model's next turn, or leaks a secret | The output isn't JSON-serializable, is too large, or carries raw data that `toModelOutput` should redact | Call the tool's `execute` from a scratch script outside the repository and inspect the value the model would receive |
| A sensitive tool ran with no approval | Approval omitted (which means `never()`), or `once()` where each call needs `always()` | Read the tool's `approval` setting |
| A subagent does the wrong task or asks for context it can't see | The message passed to it isn't self-contained: it refers to the parent's conversation | Read the exact message the parent sends; run the subagent alone with it |
| An eval passes locally and the agent misbehaves in production | The eval uses `mockModel` responses that don't match the real model's tool calls, or a route rejects production traffic | Run `eve eval` against the real model; check the route's auth for production |
