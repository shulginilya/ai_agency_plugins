# Next.js practices

Load this when `stack.py` reports Next.js. Each practice says what to do, why,
and how to check it in the code you wrote. They follow the Next.js 16 docs
(App Router); for an older major, use the APIs that version has, and follow the
repo's own patterns first. `stack.py` says which router the app uses: in a
`pages/` app, apply what is router-neutral (security, environment, images,
lint) and the repo's existing data-fetching pattern.

## Server and Client Components

- **Leave components as Server Components unless they need the browser.** Add
  `"use client"` only to a component that uses state, effects, event handlers
  or browser APIs, and put it as low in the tree as it can go. Why: a client
  boundary ships its module and everything it imports to the browser, and data
  fetched in a Server Component needs no API round trip. Check: every new
  `"use client"` file uses a hook, a handler or a browser API, and no layout or
  page got the directive only to wrap one interactive child.
- **Pass Server Components into Client Components as children, not imports.**
  Why: a Client Component that imports a module makes it client code; passed as
  `children` or a prop, it still renders on the server. Check: no new import of
  a server-only module or Server Component from a `"use client"` file.
- **Pass only serializable props across the boundary, and only the fields the
  client needs.** Why: props from a Server Component to a Client Component are
  serialized into the page, so a whole user row (hashes, emails, internal IDs)
  reaches the browser. Check: props into a Client Component are plain data
  picked field by field, never an ORM object or a function other than a
  Server Action.
- **Mark modules that must never reach the browser with `import "server-only"`.**
  Why: the build then fails if a client module imports it, instead of leaking
  a secret or a database client into a bundle. Check: new modules that read
  secrets, the database or `process.env` start with `import "server-only"`.

## Data and caching

- **Fetch in Server Components, in parallel, close to where the data is used.**
  Start independent requests together (`Promise.all`, or start them before the
  first `await`) and stream slow parts with `<Suspense>` or `loading.tsx`. Why:
  sequential awaits make a waterfall, and one slow query without a Suspense
  boundary holds the whole route. Check: no `await` of one request before
  starting an unrelated one, and slow data sits inside a Suspense boundary.
- **Don't call your own Route Handlers from Server Components.** Call the data
  function directly. Why: it is an extra HTTP hop to the same server, and it
  loses types and request context. Check: no new `fetch("/api/...")` or fetch
  to the app's own origin from server code.
- **Await the request-time APIs.** `cookies()`, `headers()`, `draftMode()`,
  `params` and `searchParams` are async from Next.js 15, and Next.js 16 removed
  synchronous access. Why: synchronous access fails on 16 and warns on 15.
  Check: every use is awaited (or passed to `use` in a Client Component), and
  page props type `params` as a `Promise`.
- **Decide what is cached on purpose.** With `cacheComponents` on, mark cached
  work with `"use cache"` plus `cacheLife` and `cacheTag`; without it, follow
  the repo's `fetch` cache options and `revalidate` exports. Why: what is cached
  and for how long is a product decision, and the default differs by version
  and config. Check: new data reads state their caching (a directive, a
  `cacheLife`, a tag or a revalidate), or are request-time on purpose.
- **Revalidate by tag after a write, with the API the semantics need.** In a
  Server Action, `updateTag` gives read-your-writes; `revalidateTag(tag,
  profile)` (the two-argument form on 16) serves stale while it refreshes;
  `refresh()` re-renders the client router. Why: a write without revalidation
  leaves cached pages showing old data. Check: every mutation you added
  revalidates the tags or paths that read the changed data.

## Server Actions and Route Handlers

- **Treat every Server Action as a public POST endpoint.** Validate its input
  with a schema and check authentication and authorization inside the action.
  Why: an exported action is reachable by a direct POST, whatever page or
  proxy check guards the UI that calls it. Check: each new action parses its
  arguments (zod or the repo's validator) and checks the session and the
  user's right to the resource before it reads or writes.
- **Put data access behind a server-only data access layer.** One module checks
  authorization and returns minimal DTOs; components and actions call it,
  never the database directly. Why: authorization in one place is checked
  once, not per page, and DTOs keep extra columns out of the client. Check: no
  new database or ORM call outside the data access layer.
- **Return errors from actions as values, and redirect after the write.**
  Return `{ errors }` for expected failures for `useActionState` to show, call
  `redirect()` outside `try/catch`, and revalidate before redirecting. Why:
  `redirect` works by throwing, so a `catch` swallows it, and a thrown
  expected error becomes an error boundary instead of a form message. Check:
  no `redirect()` inside a `try` block, and validation failures are returned.
- **Keep Route Handlers for callers outside the app.** Webhooks, third-party
  clients and mobile apps use `route.ts`; the app's own forms use Server
  Actions. Each handler checks auth and validates its body. Why: a handler is
  an open URL with no framework checks. Check: new `route.ts` handlers verify
  the caller (signature, token or session) before acting.

## Routing and files

- **Use `proxy.ts` for request interception on Next.js 16.** `middleware.ts`
  is deprecated there; `proxy` runs on Node.js. Keep it to redirects, rewrites
  and headers, not authorization of data. Why: the docs say not to rely on
  proxy, layout or page checks alone, because a matcher gap or a direct call to
  an action skips them. Check: new interception code goes in `proxy.ts` on 16,
  and data access still checks auth itself.
- **Give every route segment its error, loading and not-found states.** Add
  `error.tsx` (a Client Component), `loading.tsx` or Suspense, `not-found.tsx`
  with `notFound()`, and `app/global-error.tsx`. Every parallel route slot needs
  a `default.tsx` on 16. Why: without them an error takes down the whole page,
  and builds fail without slot defaults. Check: new segments that fetch have
  loading and error states, and new slots have `default.tsx`.
- **Navigate with `<Link>` and the router, not `<a>` or `window.location`.**
  Why: `<Link>` prefetches and keeps client state across navigations. Check:
  internal links you added use `next/link`.

## Assets, metadata and configuration

- **Use `next/image`, `next/font` and `next/script`.** Give images `width` and
  `height` (or `fill` with a sized parent) and `alt`; configure remote images
  with `images.remotePatterns`, not the deprecated `domains`. Why: they size
  and convert images, self-host fonts and defer scripts, which prevents layout
  shift and blocked rendering. Check: no new raw `<img>` for content images, no
  font `<link>` to a CDN, no blocking third-party `<script>`.
- **Set metadata with the Metadata API.** Export `metadata` or
  `generateMetadata` from layouts and pages, and use the file conventions for
  OG images, `sitemap` and `robots`. Why: it dedupes tags and streams them
  correctly; a manual `<head>` does neither. Check: new pages export a title
  and description.
- **Prefix only public values with `NEXT_PUBLIC_`.** Server secrets keep plain
  names and are read only on the server; `.env*.local` stays out of git. Why:
  `NEXT_PUBLIC_` values are inlined into the browser bundle at build time, so
  they are public and fixed at build. Check: no secret has the prefix, and no
  client module reads an unprefixed variable.
- **Lint with ESLint or Biome directly on Next.js 16.** `next lint` was removed
  and `next build` no longer lints; keep the Next.js ESLint config with the
  React hooks rules. Why: a `next lint` script fails on 16, and a build no
  longer catches lint errors. Check: the lint script runs `eslint` or `biome`;
  `stack.py` flags a `next lint` script.
