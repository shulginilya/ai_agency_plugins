# React pass

Load this when `ts_scope.py` tags a changed file `react`: a `.tsx`/`.jsx`
file, a `'use client'` module, or one that imports React, Next.js or a
`react-*` library. Read the component's whole file and its parent: most React
defects are about when code runs, not what it says.

The checks come from two sources. The correctness and security checks (hooks,
state, hydration, untrusted data, errors) are
this plugin's own; where React's docs back one, it links to the page. After
this file, apply [react-best-practices.md](react-best-practices.md): purity,
calling components and hooks, effects that are not needed, and React tests,
from react.dev and the Testing Library docs. The performance checks come from
[React Best Practices](https://github.com/vercel-labs/agent-skills/tree/main/skills/react-best-practices)
by Vercel Engineering, licensed MIT: its rules for React and Next.js, written
here in our own words as review checks. A check from the guide cites its rule;
follow the link for the guide's reasoning and its incorrect and correct
examples.

## How a practice becomes a finding

A rule is a lead, not a verdict. It becomes a finding only with a **failure
scenario** in the code under review:

- **Correctness and security:** name the interaction or data that triggers
  it and what the user sees, or who gets what they should not.
- **Performance:** give an **order-of-magnitude estimate** at the size the
  code will see: the network round trips added before the page renders, the
  kilobytes added to a route's initial bundle, the renders per keystroke or
  scroll event, the milliseconds of main-thread work. A rule broken with
  nothing measurable at stake is not a finding. When the number is not
  obvious, say how to measure it (the bundle analyzer, the React Profiler)
  rather than invent one.

Severity is the review's scale (`SKILL.md`, section 5), applied to React:

- **blocker**: a security exposure (XSS, a server action anyone can call,
  one user's data rendered for another), data loss or corruption (an
  autosave that writes a stale draft over the user's edit), or a crash or
  blank screen on a normal path.
- **major**: wrong behaviour on a plausible path, a broken contract (a
  caller, or the other side of the wire, that no longer works), or a
  performance regression on a normal path that the estimate shows users will
  notice: a full extra round trip before the page renders, a large library
  added to every page's initial bundle, input that lags on every keystroke.
- **minor**: a real defect on an unlikely path, or a performance cost that is
  measurable but small.

Put the rule id in the finding's `why`: `Why: the two queries are independent
but awaited in turn (React best practices: async-parallel)`. Name the
interaction or data and what the user sees: "typing in the search box faster
than the API responds shows results for an earlier query, because the effect
at `Search.tsx:24` sets state from every response in arrival order."

- **The stack decides.** Many rules name Next.js (`next/dynamic`, `after()`,
  `optimizePackageImports`), React Server Components (`React.cache()`), SWR,
  or recent React APIs (`useEffectEvent`, `<Activity>`, `toSorted()`). Apply
  a rule only where the project has that stack and version (`package.json`,
  `next.config.*`, the build target), and accept another tool that does the
  same job (TanStack Query for SWR, `React.lazy` for `next/dynamic`).
- **The change, not the codebase.** Report what the diff adds or makes worse.
  A slow pattern that was already there is in scope only when the diff makes
  it slower or puts it on a hotter path.

## Hooks and effects

- **Rules of hooks.** A hook called after an early `return`, inside a condition or a loop, or from a plain function. React throws "Rendered more hooks than during the previous render" when the condition flips. [react.dev: Rules of Hooks](https://react.dev/reference/rules/rules-of-hooks)
- **Effect dependencies.** A value read in `useEffect`, `useMemo` or `useCallback` but missing from the deps: the effect sees the first render's value forever (stale closure). Name the prop or state change that the effect then ignores. [react.dev: exhaustive-deps](https://react.dev/reference/eslint-plugin-react-hooks)
- **Effects that run every render.** A dependency that is a new object, array or function each render (`{...}`, `[]`, an inline arrow, a non-memoized context value) re-runs the effect on every render; with a `setState` inside, it loops. Where React Compiler is on (below), it memoizes such values, so this applies only to code the compiler does not reach. Depend on the primitive the effect reads (`user.id`, not `user`) [`rerender-dependencies`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-dependencies.md). A `useEffectEvent` function listed in the deps does the same: its identity changes every render by design [`advanced-effect-event-deps`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/advanced-effect-event-deps.md).
- **Missing cleanup.** A subscription, interval, timeout, event listener, WebSocket or observer created in an effect with no cleanup: it leaks and fires after unmount, and StrictMode's double mount makes it fire twice.
- **Async races.** A fetch in an effect with no `AbortController` or ignore flag: typing `ab` then `abc` fast can show `ab`'s results last. Name the ordering that shows stale data. [react.dev: Fetching data](https://react.dev/learn/you-might-not-need-an-effect#fetching-data)
- **`setState` from an old value.** `setCount(count + 1)` twice in one tick adds one, and a callback that closes over `count` keeps the value it was created with; use the updater form when the next state depends on the last. [`rerender-functional-setstate`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-functional-setstate.md)
- **An action modelled as state plus an effect.** A click sets `submitted`, and an effect posts when `submitted` is true. Failure: the post repeats whenever another dependency of the effect changes while the flag is still true (a theme switch, a refetched prop). Run the action in the event handler. [`rerender-move-effect-to-event`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-move-effect-to-event.md) [react.dev: Sending a POST request](https://react.dev/learn/you-might-not-need-an-effect#sending-a-post-request)
- **App-wide setup in a component effect.** Analytics or SDK initialization, or a global listener, in `useEffect(() => ..., [])`. Failure: it runs again whenever the component remounts (a route change, a key change, StrictMode in development), double-counting events or stacking listeners. Guard it at module level or move it to the entry module. [`advanced-init-once`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/advanced-init-once.md) [react.dev: Initializing the application](https://react.dev/learn/you-might-not-need-an-effect#initializing-the-application)
- **A component defined inside another component.** `function Row() { ... }` declared in a parent's body. Failure: every parent render creates a new component type, so React remounts it: an input inside loses focus and its text on each keystroke, and its state resets. [`rerender-no-inline-components`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-no-inline-components.md)

## State

- **Mutation.** `state.items.push(x); setState(state)` or sorting a state array in place: same reference, so React skips the render. `.sort()` and `.reverse()` on a prop also mutate the parent's array; copy first or use `toSorted()` where the build target has it. [`js-tosorted-immutable`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-tosorted-immutable.md) [react.dev: Props and state are immutable](https://react.dev/reference/rules/components-and-hooks-must-be-pure#props-and-state-are-immutable)
- **Props copied into state.** `useState(props.value)` reads the prop once; a later prop change never shows. State synced from props or other state in an effect is the same defect: a render shows the stale value before the effect fixes it, and the two drift when one path forgets the update. Derive it during render, or key the component. [`rerender-derived-state-no-effect`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-derived-state-no-effect.md) [react.dev: Updating state based on props or state](https://react.dev/learn/you-might-not-need-an-effect#updating-state-based-on-props-or-state)
- **Controlled to uncontrolled.** `value={maybeUndefined}` on an input switches modes when the value arrives, and React warns and drops edits.
- **Keys.** Index keys on a list that can reorder, insert or delete: state and focus stay with the position, not the item. Duplicate keys drop items.
- **`&&` with a number.** `{items.length && <List />}` renders `0` when the list is empty, and `NaN` renders as text. Use a boolean condition or a ternary. [`rendering-conditional-render`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-conditional-render.md)
- **Stored state without a version, or with secrets.** A value read back from `localStorage` as the current type with no version in the key and no validation: after a deploy changes the shape, the old value breaks the parse or the render. Or a token, an email or a whole user object written there, readable by any script on the origin. [`client-localstorage-schema`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/client-localstorage-schema.md)

## Server, client and hydration

- **Hydration mismatch.** `Date.now()`, `Math.random()`, `new Date()` formatting in the user's locale, `window`, `localStorage` or `typeof window` checks during render of a server-rendered component: the server HTML differs from the client's first render. For client-only data that must show without a flash (a theme, a stored preference), an inline script that sets it before hydration is the fix, not an effect after mount [`rendering-hydration-no-flicker`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-hydration-no-flicker.md). `suppressHydrationWarning` is for an expected one-node difference such as a timestamp; anywhere else it hides a real mismatch and the wrong server content stays [`rendering-hydration-suppress-warning`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-hydration-suppress-warning.md).
- **Server-only code in the client bundle.** A `'use client'` module (or a module it imports) that reads a secret from `process.env`, imports a database client, or a server action file without `'use server'`. In Next.js only `NEXT_PUBLIC_*` variables reach the browser; anything else is `undefined` there, or worse, gets inlined into the bundle by a custom `define`.
- **Server actions without their own auth check.** A `'use server'` function that reads or changes data with no authentication and authorization check inside it, trusting middleware, a layout or the page that renders the form. Failure: anyone can call the action's endpoint directly, with another user's id. Its input needs the same validation as any route; run the node pass on it too. [`server-auth-actions`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-auth-actions.md)
- **Request data in module state.** A module-level `let`, or a mutable module-level object, written during a server render or a server action (`currentUser = await auth()`). Failure: concurrent requests in one process overwrite each other, and one user's data renders on another user's page. [`server-no-shared-module-state`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-no-shared-module-state.md)
- **Whole records passed to client components.** A server component passing a full database row or API object as a prop to a `'use client'` component. Failure: every field is serialized into the page's HTML and RSC payload, so private fields (a password hash, an email, internal flags) reach the browser, and the page carries kilobytes the client never reads. Pass only the fields it uses. [`server-serialization`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-serialization.md)

## Data fetching and waterfalls

- **Independent awaits in sequence.** `const a = await getA(); const b = await getB();` where `b` does not need `a`, in a server component, route handler, server action or client loader. Failure: the latency is the sum, one extra round trip per await. Start them together with `Promise.all`, and when only some depend on others, start each as soon as its inputs exist [`async-parallel`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-parallel.md) [`async-dependencies`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-dependencies.md). In route handlers and server actions, start independent work first and await it where it is used [`async-api-routes`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-api-routes.md).
- **An await before a branch that does not need it.** An `await` at the top of a function whose early return or other branch never uses the result, or a remote flag awaited before a cheap local condition that already decides the branch. Failure: every call pays the round trip, including the ones that return early. [`async-defer-await`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-defer-await.md) [`async-cheap-condition-before-await`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-cheap-condition-before-await.md)
- **A server component tree that fetches in sequence.** A parent awaits its data before rendering children that fetch their own, or a list awaits each item's nested data in a loop. Failure: the page waits for the chain of round trips, and the slowest item holds up the rest. Fetch in sibling components, or start the fetches together and chain each item's dependent fetch inside its own promise. [`server-parallel-fetching`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-parallel-fetching.md) [`server-parallel-nested-fetching`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-parallel-nested-fetching.md)
- **A page that awaits all its data before showing anything.** An async page or layout that awaits every query at the top with no boundary around it: no `<Suspense>` above it and, in the App Router, no `loading.tsx` in its segment. Failure: the first byte waits for the slowest query; name it and its latency. Put the slow part behind `Suspense` so the shell streams first. Where a `loading.tsx` or a parent boundary already streams the shell, the finding is only content inside the page that an unrelated slow query holds back. [`async-suspense-boundaries`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/async-suspense-boundaries.md)
- **The same request made per component.** Several component instances each fetching the same endpoint in an effect on mount. Failure: N identical requests per page load. Share it through the app's data library (SWR, TanStack Query) or lift it up. [`client-swr-dedup`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/client-swr-dedup.md)
- **The same server lookup repeated in one request.** The session, the current user or a config row loaded through a database, ORM, auth or file call by several server components in the same render. Failure: one query per component per request. Wrap it in `React.cache()`; for data many requests share, use a bounded cross-request cache. In Next.js, identical GET `fetch` calls in one render are already deduplicated, so the same `fetch` in several components is not a finding. [`server-cache-react`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-cache-react.md) [`server-cache-lru`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-cache-lru.md)
- **Static I/O per request.** A route or server component reading a font, a logo or a static JSON file from disk or the network on every request. Failure: I/O on every request for bytes that never change. Load it once at module level. [`server-hoist-static-io`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-hoist-static-io.md)
- **Logging or analytics awaited before the response.** Failure: every response waits for them. Use `after()` in Next.js, or the platform's `waitUntil`. A promise left running without either is safe only on a long-lived server: on serverless and edge runtimes the work can be cut off when the response ends, and the logs go missing. [`server-after-nonblocking`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-after-nonblocking.md)

## Bundle size

- **A heavy component in the initial bundle.** An editor, chart, map or PDF viewer imported statically by a route that shows it only after an interaction or below the fold. Failure: give the kilobytes it adds to that route's first load. Load it with `next/dynamic` or `React.lazy`. [`bundle-dynamic-imports`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-dynamic-imports.md)
- **Code or data for a feature that may never run.** A large module or dataset imported eagerly for a feature behind a flag, a modal or a rarely used branch. Failure: every visitor downloads it. Import it when the feature activates. [`bundle-conditional`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-conditional.md)
- **Barrel imports from a large library.** A named import from a package whose entry file re-exports thousands of modules, where nothing rewrites it into direct imports. Next.js 13.5+ already does that for a built-in list of packages (among them `lucide-react`, `@mui/material`, `@mui/icons-material`, `react-icons/*`, `date-fns`, `lodash-es`, `rxjs`; the full list is in the [`optimizePackageImports` docs](https://nextjs.org/docs/app/api-reference/config/next-config-js/optimizePackageImports)) and for any package the app adds under `optimizePackageImports` in `next.config`. So it is a finding only for a package neither covers, or outside Next.js 13.5+. Failure: dev boot and cold starts load the whole library's re-exports (the guide measures 200 to 800 ms), and a production build that cannot tree-shake the package (a CommonJS one such as `lodash`) ships them. [`bundle-barrel-imports`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-barrel-imports.md)
- **Analytics, logging or error tracking in the critical path.** A third-party SDK imported by the root layout and initialized before hydration. Failure: give the kilobytes and main-thread time it adds before the page is interactive. Load it after hydration. [`bundle-defer-third-party`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-defer-third-party.md)
- **Paths the bundler cannot analyze.** ``import(`./locales/${lang}`)``, `require(name)` or a file path built from a variable. Failure: the bundler includes every file the pattern could match, or output tracing ships a whole directory with the server bundle. [`bundle-analyzable-paths`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-analyzable-paths.md)
- **A render-blocking script.** A `<script src>` in the document head with neither `defer` nor `async`, or `next/script` with a blocking strategy for code that is not critical. Failure: the page does not render until the script downloads and runs. [`rendering-script-defer-async`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-script-defer-async.md)

## React Compiler

It is on when `babel-plugin-react-compiler` is in the Babel or Vite config, or
`reactCompiler` is set in `next.config` (`experimental.reactCompiler` on Next.js
15), or `experiments.reactCompiler` in Expo's app config. The compiler memoizes components and hooks itself, so there never ask for
`useMemo`, `useCallback` or `memo` to stop a re-render or a recomputation. Never
ask to remove memoization that is already there either: that can change what the
compiler produces. [React Compiler](https://react.dev/learn/react-compiler/introduction)
[Next.js: reactCompiler](https://nextjs.org/docs/app/api-reference/config/next-config-js/reactCompiler)

The checks below still apply where the compiler does not reach: a function with
`"use no memo"`; in annotation mode (`compilationMode: 'annotation'`), one
without `"use memo"`; one that breaks the Rules of React, which it skips; an
expensive function that is not a component or hook and runs for many components;
and everything memoization does not fix (long lists, input that waits for a
render, subscriptions to values that change on every event).

## Re-renders and rendering

- **Derived data recomputed** on every render over a large list with no `useMemo`: give the size where it hurts. Expensive work above an early return runs even when the component renders nothing; move it into a memoized child [`rerender-memo`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-memo.md). One `useMemo` that does two independent expensive things recomputes both when either input changes [`rerender-split-combined-hooks`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-split-combined-hooks.md).
- **Expensive initial state computed every render.** `useState(parse(bigString))` runs the computation on every render though only the first result is kept. Pass a function: `useState(() => parse(bigString))`. [`rerender-lazy-state-init`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-lazy-state-init.md)
- **`memo` defeated by a default prop.** A memoized component with a default `[]`, `{}` or function parameter: every call without the prop passes a new value, so `memo` never skips. Hoist the default to a constant. [`rerender-memo-with-default-value`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-memo-with-default-value.md)
- **Subscribing to more than the render uses.** Reading `useSearchParams()` or a store value only inside a callback, or subscribing to a continuous value (scroll position, window width) when the render needs one boolean. Failure: the component re-renders on every change; give the rate (per scroll event, per resize frame). Read it in the callback, or subscribe to the derived boolean. [`rerender-defer-reads`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-defer-reads.md) [`rerender-derived-state`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-derived-state.md)
- **State for values that change on every event.** `setPosition` on every `mousemove`, `scroll` or animation frame for a value the render does not need each time. Failure: a render per event. Keep it in a ref. [`rerender-use-ref-transient-values`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-use-ref-transient-values.md)
- **Input that waits for an expensive render.** A keystroke that synchronously filters or renders a large list. Failure: give the list size and the lag per keystroke. Mark the update as a transition, or render the list from `useDeferredValue`. [`rerender-transitions`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-transitions.md) [`rerender-use-deferred-value`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-use-deferred-value.md)
- **A long list rendered whole.** Thousands of rows rendered at once with no virtualization and no `content-visibility: auto`. Failure: give the row count and the render or layout time. [`rendering-content-visibility`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-content-visibility.md)
- **Scroll held by a listener.** `addEventListener` for `touchstart`, `touchmove` or `wheel` on an element other than `window`, `document` or `document.body`, without `{ passive: true }`, whose handler never calls `preventDefault()`. Failure: the browser waits for the handler before it scrolls, so scrolling lags on touch devices. React's `onTouchStart`, `onTouchMove` and `onWheel` props are already passive (React 17+), and browsers make these listeners passive by default on `window`, `document` and `document.body`; neither is a finding. [`client-passive-event-listeners`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/client-passive-event-listeners.md)
- **Layout thrashing.** A loop that writes a style and then reads a layout value (`offsetWidth`, `getBoundingClientRect()`) for each element. Failure: a forced reflow per element; give the count. Read all, then write all, or toggle a class. [`js-batch-dom-css`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-batch-dom-css.md)
- **Synchronous storage in a hot path.** `localStorage`, `sessionStorage` or `document.cookie` read in render for every item of a list, or on every event. Failure: synchronous storage access per read. Read once and keep it in memory. [`js-cache-storage`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-cache-storage.md)
- **Quadratic lookups.** `.find()`, `.includes()` or `.indexOf()` inside a loop over another large array. Failure: give n × m at the expected sizes. Build a `Map` or `Set` once. [`js-set-map-lookups`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-set-map-lookups.md) [`js-index-maps`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-index-maps.md)

## Rendering untrusted data

- `dangerouslySetInnerHTML` with anything a user or an API controls, without a sanitizer: stored XSS.
- `href={url}` or `src={url}` from user data: `javascript:` URLs run script. Allow `http:`/`https:` (and what the app needs) only.
- Spreading untrusted objects into props (`<a {...userProps}>`) can set event handlers or `dangerouslySetInnerHTML`.

## Errors and loading

- A component that throws during render with no error boundary above it unmounts the whole tree: name the data that makes it throw.
- A `Suspense` boundary missing above a component that suspends, or a loading state that never ends because an error path never sets it back.
- A form that submits twice on double click or Enter because nothing disables it while the request is in flight.

## Accessibility

Apply [accessibility.md](accessibility.md): keyboard and focus, names and text
alternatives and what a screen reader hears. It covers only what a diff can show.

## Next.js: redirects and not-found

Any Next.js App Router app.

- **`redirect()` or `notFound()` caught.** `redirect()`, `permanentRedirect()` or `notFound()` called inside a `try` block, or in a function a `try` calls, whose `catch` does not throw the error again. These work by throwing, so the `catch` swallows them. Failure: after a save the user stays on the form and sees "something went wrong" although the write succeeded, or a missing record renders a broken page instead of the 404. Call it outside the `try`, or call `unstable_rethrow(error)` first in the `catch`; a `catch` that rethrows is not a finding. This is about the code on the server. In a client `try` around a Server Action that redirects, the router has already navigated, so never report that the user stays on the page. [redirect](https://nextjs.org/docs/app/api-reference/functions/redirect) [unstable_rethrow](https://nextjs.org/docs/app/api-reference/functions/unstable_rethrow)

## Next.js: caching without Cache Components

Apply these only to an App Router app that does not set `cacheComponents: true`
in `next.config` (with it, use the Next.js 16 section below). Check the version
in `package.json`: Next.js 14 and 15 cache by default differently.

- **A write that leaves the cached read.** A Server Action or Route Handler changes data that is read through `fetch` with `cache: 'force-cache'` or `next.revalidate`, through `unstable_cache`, or on a prerendered page, and calls neither `revalidateTag` nor `revalidatePath` for it. Failure: the user saves and keeps seeing the old value until the revalidate time passes, or for good when none is set. On Next.js 16, `revalidateTag` with `'max'` or another non-zero profile still serves the old value to the next request: where the user must see their own write, use `updateTag` (Server Actions), `revalidateTag` with `{ expire: 0 }` or `revalidatePath`. [Caching and revalidating](https://nextjs.org/docs/app/guides/caching-without-cache-components)
- **An `unstable_cache` key that misses an input.** The cached function reads a variable from the surrounding scope (a user or tenant id) that is neither an argument nor in the key parts. Failure: the first caller's result is served to the next one, so user B sees user A's data. A **blocker** when private data crosses users. Calling `cookies()` or `headers()` inside it is not supported either: read them outside and pass the values in. [unstable_cache](https://nextjs.org/docs/app/api-reference/functions/unstable_cache)
- **A page frozen at build time.** A page that reads changing data on the server (a `fetch`, database or SDK call in the page, its layout or a server component), uses no request-time API (`cookies()`, `headers()`, `searchParams`) and sets no `revalidate`, `dynamic = 'force-dynamic'` or `cache: 'no-store'`. Failure: it is prerendered by `next build`, so production shows the build's data until the next deploy; development renders on every request and hides it. Data fetched in the browser, or a route `next build` lists as dynamic, is not a finding: run it when unsure. [Caching and revalidating](https://nextjs.org/docs/app/guides/caching-without-cache-components)
- **A default that depends on the version.** On Next.js 13 and 14, a new `fetch` that reads data with no `cache` option, or a `GET` Route Handler that does not read the request, is cached. Failure: name the data that goes stale. Such a `fetch` is not cached after `cookies()` or `headers()`, in a `POST` Route Handler, under `dynamic = 'force-dynamic'` or a `fetchCache` that skips the cache, or with an `Authorization` or `Cookie` header below another uncached request. In a diff that upgrades to 15 or later, calls that relied on that default are no longer cached: name the backend or paid API that now gets every request. [Upgrading to 15](https://nextjs.org/docs/app/guides/upgrading/version-15)

## Next.js: Middleware

Apps with a `middleware.ts` (or `.js`): Next.js 15 or earlier, and a 16 app
that keeps it for the Edge runtime. A `proxy.ts` follows the section below.

- **The middleware as the only access check.** A page, Route Handler, API route or Server Action that returns private data or writes, trusting `middleware.ts` to have checked the session. Failure: a path the `matcher` leaves out, a moved action (it is a POST to the page that uses it) or a bypass in the framework reaches it with no check; name the one anyone can call. Check again where the data is read. A **blocker** when private data or a write is exposed. [Middleware](https://nextjs.org/docs/15/app/api-reference/file-conventions/middleware)
- **A matcher that misses.** A `matcher` that does not cover a protected path (`/dashboard` without `/dashboard/:path*`, a negative lookahead that excludes `api`), or one built from a variable. Failure: name the URL the middleware never runs for; a variable is ignored at build time, so the matcher is not what the code says. [Middleware: matcher](https://nextjs.org/docs/15/app/api-reference/file-conventions/middleware#matcher)
- **A middleware version with the authorization bypass.** Authorization in middleware on `next` before 12.3.5, 13.5.9, 14.2.25 or 15.2.3 on its line (11.x too), self-hosted. Failure: a request with a crafted `x-middleware-subrequest` header skips the middleware. Upgrade; rate it as section 2b says, so a version that was already there does not block an unrelated change. Moving authorization into middleware on such a version is a **blocker**. [GHSA-f82v-jwr5-mffw](https://github.com/advisories/GHSA-f82v-jwr5-mffw)

## Next.js: Pages Router

Files under `pages/` (or `src/pages/`). The App Router sections do not apply to
them.

- **An API route or `getServerSideProps` with no access check.** A handler in `pages/api` or a `getServerSideProps` that reads or changes private data with no session and ownership check of its own; a check in the page component or a redirect in the browser does not count. Failure: anyone who requests the URL gets the data or makes the change. A **blocker**. [Authentication](https://nextjs.org/docs/pages/guides/authentication)
- **Private data returned as props.** `getServerSideProps` or `getStaticProps` returning a whole record or a token. Failure: every prop is serialized into the page's HTML and its data request, whether or not the component renders it. Return only the fields the page uses. [getServerSideProps](https://nextjs.org/docs/pages/api-reference/functions/get-server-side-props)
- **A fallback page that reads missing props.** `getStaticPaths` with `fallback: true` and a component that does not check `router.isFallback`. Failure: the first visit to an ungenerated path renders with empty props and `post.title` throws, which also breaks `next build`. [getStaticPaths](https://nextjs.org/docs/pages/api-reference/functions/get-static-paths)
- **A failed fetch cached as the page.** `getStaticProps` with `revalidate` that returns props or `notFound` when its fetch failed (`res.ok` unchecked, a `catch` returning empty data). Failure: the error state replaces the good page for everyone until the next regeneration. Throw, so the last good page keeps being served. [Incremental Static Regeneration](https://nextjs.org/docs/pages/guides/incremental-static-regeneration)
- **A webhook body already parsed.** An API route that verifies a signature computed over the raw body (Stripe, GitHub, Svix and the like) without `export const config = { api: { bodyParser: false } }`. Failure: it checks a re-serialized body, so real events are rejected, or the check gets dropped. [API Routes](https://nextjs.org/docs/pages/building-your-application/routing/api-routes)
- **A request that never gets a response.** An API route with a branch, often an unhandled method or a `catch`, that neither responds nor ends. Failure: that request hangs until it times out. [API Routes](https://nextjs.org/docs/pages/building-your-application/routing/api-routes)

## Next.js 16: Cache Components and Proxy

Apply these checks only to a Next.js 16+ app: the cache checks when
`next.config` sets `cacheComponents: true`, the proxy checks when the app has a
`proxy.ts` (or `.js`). Skip this section otherwise: older versions cache
differently, and a `middleware.ts` follows the Middleware rules above. Next.js
changes fast, so where the repository bundles its docs
(`node_modules/next/dist/docs/`), read them over this list. Several of these
fail only at run time, or only when `next build` runs, so tsc and lint pass.

- **A `use cache` entry shared across users.** A plain `'use cache'` or `'use cache: remote'` function or component is shared by every request: its key is its arguments and the values it closes over, nothing else. Failure: a cached function that returns private data and takes a resource id but not the user's (`getInvoice(invoiceId)`), called from a page whose access check runs only on some paths, serves user A's cached invoice to user B. Check access outside the cache on every path that calls it, and pass the user's id in when the data differs per user. Session-bound reads belong in `'use cache: private'`, which is kept in the browser only. A **blocker** when private data crosses users. [use cache](https://nextjs.org/docs/app/api-reference/directives/use-cache) [use cache: private](https://nextjs.org/docs/app/api-reference/directives/use-cache-private)
- **Request data reached from a cached scope.** `cookies()`, `headers()`, `searchParams` or `connection()` called from a `use cache` function, or from any helper it calls (an auth helper that reads the session cookie deep inside). Failure: on a dynamically rendered route this passes `next build` and throws `next-request-in-use-cache` under `next start` on the first request, a crash on a normal path. A promise kept in a module-level `Map` for deduplication and awaited inside the cached function stalls it the same way. Read request data outside and pass the values in. [next-request-in-use-cache](https://nextjs.org/docs/messages/next-request-in-use-cache)
- **Errors from a cached function.** An error thrown inside `use cache` crosses a serialization boundary: the caller gets a rebuilt `Error`, so `instanceof NotFoundError` is false and custom fields like `code` or `status` are gone, while the types still promise them. Failure: a `catch` that maps `NotFoundError` to a 404 returns 500 for a missing record. Return a serializable result (`{ ok: false, code: 'NOT_FOUND' }`) and branch on it. [use cache](https://nextjs.org/docs/app/api-reference/directives/use-cache)
- **A write that the writer does not see.** A Server Action that changes data read through a cached function and either never invalidates that read's tag or path, or invalidates it with a nonzero `expire` such as `revalidateTag(tag, 'max')`, which keeps serving the stale entry while it refreshes. Failure: the user saves, the page re-renders with the old value, and the edit looks lost until the cache life ends. `updateTag`, `revalidateTag(tag, { expire: 0 })` (or a profile with `expire: 0`) and `revalidatePath` of the rendered path all show the write at once in a Server Action, so each of them is not a finding. In a Route Handler use `revalidateTag(tag, { expire: 0 })`: `updateTag` throws outside a Server Action. [updateTag](https://nextjs.org/docs/app/api-reference/functions/updateTag) [revalidatePath](https://nextjs.org/docs/app/api-reference/functions/revalidatePath)
- **`revalidateTag` with one argument.** Deprecated, and its type already requires the second argument, so tsc reports it in TypeScript; in a `.js` file or behind a cast it still expires the tag at once, like `updateTag`. The finding is the migration: a diff that adds `'max'` to an existing call in a Server Action switches it to stale-while-revalidate. Failure: the edit the action saves no longer shows after it returns (the check above). [revalidate-tag-single-arg](https://nextjs.org/docs/messages/revalidate-tag-single-arg)
- **Request data outside `<Suspense>`.** An uncached `fetch`, database call, `await connection()`, `cookies()` or `headers()` in a page or layout with no `<Suspense>` boundary close to it. Failure: `next build` stops with a blocking-prerender error, or, where an ancestor boundary lets the build pass, client navigations to the route block until the data arrives instead of showing a fallback. When the repo's checks don't run `next build`, run it before calling this one. `Date.now()`, `Math.random()` or `crypto.randomUUID()` before any uncached data fails the same way. Not a finding for a page, or a nested layout, under a `loading.js` in its segment or an ancestor (it wraps them in `<Suspense>`). That does not cover the `layout.js` in the same segment as the `loading.js`: data read there needs its own `<Suspense>`, or the build fails. Also not a finding when the page or layout opts out with `export const instant = false`. [blocking-prerender-dynamic](https://nextjs.org/docs/messages/blocking-prerender-dynamic)
- **The proxy as the only access check.** A page, Route Handler or Server Function that trusts `proxy.ts` to have checked the session. A Server Function is a POST to the page that uses it, so a `matcher` that excludes a path, or a refactor that moves the action, also skips the proxy for that Server Function. Failure: name the excluded path and the action or route anyone can then call without a session. `matcher` values must be constants too: a variable is ignored at build time. Check auth again where the data is read. A **blocker** when private data or a write is exposed. [proxy](https://nextjs.org/docs/app/api-reference/file-conventions/proxy)
- **`runtime` set in `proxy.ts`.** The proxy always runs on Node.js. Failure: `export const config = { runtime: 'nodejs' }` (or `'edge'`) in `proxy.ts` makes `next build` fail; an app that needs the Edge runtime keeps `middleware.ts`. [middleware-to-proxy](https://nextjs.org/docs/messages/middleware-to-proxy)

## Not findings

These rules from the guide are sound advice but cannot carry a finding on
their own: they are micro-optimizations, styling choices, or improvements to
propose rather than defects in a change. Never report them as such. When one
causes a real, measurable cost in a hot path, that cost is the finding, under
the check above it falls under (quadratic lookups, layout thrashing, input
that waits for a render).

- Micro-optimizations of plain JavaScript: [`js-cache-function-results`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-cache-function-results.md), [`js-cache-property-access`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-cache-property-access.md), [`js-combine-iterations`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-combine-iterations.md), [`js-early-exit`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-early-exit.md), [`js-flatmap-filter`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-flatmap-filter.md), [`js-hoist-regexp`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-hoist-regexp.md), [`js-length-check-first`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-length-check-first.md), [`js-min-max-loop`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-min-max-loop.md), [`js-request-idle-callback`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/js-request-idle-callback.md).
- Memoization and JSX-hoisting choices: [`rerender-simple-expression-in-memo`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rerender-simple-expression-in-memo.md), [`rendering-hoist-jsx`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-hoist-jsx.md).
- Rendering polish and newer APIs to prefer: [`rendering-svg-precision`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-svg-precision.md), [`rendering-animate-svg-wrapper`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-animate-svg-wrapper.md), [`rendering-activity`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-activity.md), [`rendering-usetransition-loading`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-usetransition-loading.md).
- Improvements to propose, not defects: preloading on intent and resource hints ([`bundle-preload`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/bundle-preload.md), [`rendering-resource-hints`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/rendering-resource-hints.md)), sharing global listeners through SWR ([`client-event-listeners`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/client-event-listeners.md)), avoiding duplicate serialization in RSC props ([`server-dedup-props`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/server-dedup-props.md)).
- Stable-callback patterns, which the hooks checks above already cover when a stale closure or a re-subscription actually breaks something: [`advanced-event-handler-refs`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/advanced-event-handler-refs.md), [`advanced-use-latest`](https://github.com/vercel-labs/agent-skills/blob/main/skills/react-best-practices/rules/advanced-use-latest.md).
