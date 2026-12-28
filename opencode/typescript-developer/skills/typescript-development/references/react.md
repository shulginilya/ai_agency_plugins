# React practices

Load this when `stack.py` reports React. Each practice says what to do, why,
and how to check it in the code you wrote. Use the APIs of the React version
the repo declares; follow its own component patterns first.

## Components and rendering

- **Keep components and hooks pure.** Render returns the same output for the
  same props, state and context; no mutation of props, state or module
  variables during render, no side effects in render. Why: React may render a
  component twice, in any order, or not commit at all (Strict Mode, concurrent
  rendering, the React Compiler). Check: nothing in a component body outside
  an effect or an event handler writes to anything.
- **Never mutate state; replace it.** Copy with spread, `map`, `filter`,
  `toSorted`, `structuredClone` for deep updates, or use the repo's immer.
  Why: a mutated object keeps its identity, so React skips the re-render and
  memoised children show stale data. Check: no `push`, `splice`, `sort` or
  property assignment on a state value.
- **Call hooks at the top level only, and components only as JSX.** No hook in
  a condition, loop or nested function; no `Component()` call. Why: hook order
  identifies state; a called component loses its own hooks. Check: the
  rules-of-hooks lint rule is clean, and new components are rendered as
  `<Component />`.
- **Give list items a stable key from the data.** Never the array index for a
  list that can reorder, filter or insert. Why: an index key moves state and
  DOM to the wrong row. Check: every `.map` to JSX you added keys on an ID.
- **Keep state minimal and derive the rest during render.** Don't store what
  you can compute from props or other state. Why: a copy goes stale and needs
  an effect to sync it, which renders twice. Check: no new state is set only
  from other state or props.
- **Put state where it is used, and lift it only as far as needed.** Why:
  state too high re-renders everything below it; state too low forces prop
  copies. Check: each new piece of state lives in the lowest common owner of
  its readers.

## Effects

- **You probably don't need an effect.** Transform data during render, handle
  user events in event handlers, reset state with a `key`, and fetch through
  the framework or the repo's data library. Why: an effect that sets state
  renders twice and races. Check: each `useEffect` you added synchronises with
  something outside React (a subscription, the DOM, a non-React widget).
- **Clean up every effect and list every dependency.** Return the unsubscribe,
  abort or clear; don't silence the exhaustive-deps rule. Why: a missing
  cleanup leaks and fires after unmount; a missing dependency reads stale
  values. Check: each effect returns its cleanup, and the lint rule is clean
  without a disable comment.
- **Abort or ignore stale async results.** When an effect fetches, pass an
  `AbortController` signal and abort in the cleanup, or track an `ignore`
  flag. Why: a slow earlier response overwrites a newer one. Check: every
  fetch in an effect is cancelled in its cleanup.

## React 19 data and forms

- **Use Actions for mutations.** `<form action={fn}>`, `useActionState` for
  the result and pending state, `useFormStatus` in a submit button,
  `useTransition` for non-form updates. Why: React tracks pending state, errors
  and ordering for you; hand-rolled `isLoading` flags get out of sync. Check:
  new forms on React 19 use actions unless the repo's form library owns them.
- **Show optimistic updates with `useOptimistic`, and let them roll back.**
  Why: the optimistic value is dropped automatically when the action fails or
  ends. Check: an optimistic UI you built shows the real result or an error
  when the action settles.
- **Read promises and context with `use` where it fits.** Pass a promise
  created outside the component (by a Server Component, a loader or a cache),
  never one created during render. Why: a promise created during render is
  new every render and suspends forever. Check: every `use(promise)` you
  added reads a promise made outside the component.
- **Put Suspense and error boundaries where the UI can wait or fail.** Why:
  without a boundary, one slow or failing part blanks the whole page. Check:
  each part of the UI that suspends or can throw sits under a `Suspense` with a
  fallback and an error boundary.

## Performance

- **Measure before memoising, and follow the repo's React Compiler setup.**
  When the compiler is on, don't add `useMemo`, `useCallback` or `memo` by
  hand; when it is off, add them only where a profile or a costly child shows
  the need. Why: manual memoisation is noise at best and a stale-closure bug at
  worst. Check: each memo you added has a reason in the code or the PR.
- **Avoid request waterfalls.** Start independent fetches together (in
  parallel, or hoisted to a loader or a Server Component), and don't fetch in a
  child only after its parent's fetch finished. Why: each level of the tree
  adds a full round trip. Check: a page you built makes its independent
  requests at the same time.
- **Split code at routes and for heavy, rarely used widgets.** Use `lazy` with
  `Suspense`, or the framework's dynamic import, and import from a package's
  exact entry, not its barrel file. Why: one big bundle delays every page.
  Check: a heavy dependency you added isn't in the main bundle unless every page
  needs it.
- **Virtualise long lists.** Why: rendering thousands of rows freezes the main
  thread. Check: a list that can hold hundreds of items or more uses the repo's
  virtualiser or pagination.

## Accessibility

- **Use the semantic element first.** A `button` for actions, an `a` with
  `href` for navigation, a `label` for every input, headings in order. Why:
  native elements bring keyboard support and screen-reader names for free.
  Check: no `div` or `span` with `onClick`; every input has a label.
- **Keep everything usable with the keyboard, with visible focus.** Manage focus
  when a dialog opens and closes. Why: keyboard and screen-reader users can't
  reach a mouse-only control. Check: every new interaction works with Tab,
  Enter, Space and Escape, and focus returns where it came from.
- **Announce what changes.** Errors tied to their field with
  `aria-describedby`, status messages in a live region. Why: a change shown
  only by colour or position is invisible to some users. Check: new error and
  status text is reachable by a screen reader.

## Testing

- **Test what the user sees with Testing Library.** Query by role, label and
  text (`getByRole`), act with `user-event`, and assert on visible output. Why:
  tests of state or implementation details break on refactors and miss what
  users hit. Check: new tests use no `container.querySelector`, test IDs only
  where nothing accessible exists, and no assertions on internal state.
- **Await what is async.** Use `findBy*` and `await user.click(...)`, never
  arbitrary `waitFor` sleeps. Why: unawaited updates give act warnings and
  flaky tests. Check: the test run prints no act warnings.
- **Cover loading, empty and error states, not just the loaded one.** Why:
  those are the states users hit on a bad network and the ones nobody clicks
  through by hand. Check: each async component you built has a test for each
  state it can show.
