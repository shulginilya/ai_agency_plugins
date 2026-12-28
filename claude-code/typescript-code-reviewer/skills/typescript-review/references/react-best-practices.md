# React best practices

Load this in the **react** pass, after [react.md](react.md), and apply every
section. The **tests** pass applies its Testing section to the tests of
`react` files. `react.md` holds the checks for effect dependencies, cleanup,
races, state and hydration; this file adds what it leaves out and repeats
none of it.

The checks come from two sources: React's own docs at
[react.dev](https://react.dev), licensed CC BY 4.0, and the
[Testing Library docs](https://testing-library.com/docs), licensed MIT
([testing-library-docs](https://github.com/testing-library/testing-library-docs/blob/main/LICENSE)).
They are written here in our own words as review checks, so the failure each
one names is this plugin's reading, not a quote. Follow a check's link for the
source's reasoning and examples.

## How a practice becomes a finding

A rule is a lead, not a verdict. Breaking one is a finding only when you can
write its **failure scenario**: the interaction, data or test run that
triggers it, and the crash, wrong screen, lost data or falsely green test that
follows. Severity is the review's scale (`SKILL.md`, section 5):

- **blocker**: a crash, a render loop or a blank screen on a normal path; data
  loss, such as input saved under the wrong record.
- **major**: wrong behaviour on a plausible path, or a test that passes while
  the behaviour it names is broken.
- **minor**: a real defect on an unlikely path.

Put the page in the finding's `why`: `Why: render writes to a module-level
array (react.dev: components must be pure)`.

- **The stack decides.** Apply a check only where the project has that React
  version and testing setup (`package.json`, the test config and setup files).
- **The change, not the codebase.** Report what the diff adds or makes worse.

## Purity and immutability

- **A new value on every render.** `Math.random()`, `new Date()` or `crypto.randomUUID()` read during render and used as a key, an id or something shown. Failure: the value changes on the next re-render, so a keyed row remounts and loses its input, or an id saved elsewhere stops matching. With server rendering, a shown value differs from the server's, so React reports a hydration error and renders it again on the client; a mismatched attribute such as `id` only logs a warning and is not a failure on its own. Create it once (state initializer, `useId`) or where the event happens. [Components must be idempotent](https://react.dev/reference/rules/components-and-hooks-must-be-pure#components-and-hooks-must-be-idempotent)
- **A side effect during render.** A request, an analytics call, a `document.title` or DOM write, or a `ref.current` write that other renders read, in the component body. Failure: React may render a component more than once, or render and throw the result away, so the request is sent twice or for a screen never shown. Move it to the event handler or an effect. A one-time lazy initialization of a ref or a local value is not a finding. [Side effects must run outside of render](https://react.dev/reference/rules/components-and-hooks-must-be-pure#side-effects-must-run-outside-of-render)
- **Render writing to something outside it.** A module-level array, map or counter changed while rendering. A value created inside the same render is fine to change. Failure: every re-render adds to it, so a list shows duplicated rows, and two instances of the component share the data. [Local mutation](https://react.dev/reference/rules/components-and-hooks-must-be-pure#mutation)
- **Changing a value React or a hook handed over.** A write to a context value or a hook's return value, to an argument already passed to a hook, or to an object after it was used in JSX. Failure: no re-render happens, or a memoized result stays stale, and other consumers see data changed under them. Copy, then change the copy. [Return values and arguments to hooks are immutable](https://react.dev/reference/rules/components-and-hooks-must-be-pure#return-values-and-arguments-to-hooks-are-immutable) [Values are immutable after being passed to JSX](https://react.dev/reference/rules/components-and-hooks-must-be-pure#values-are-immutable-after-being-passed-to-jsx)

## Calling components and hooks

- **A component called as a function.** `{Row(item)}` or `Article()` instead of `<Row />`, for a component that uses hooks. Failure: its hooks become the caller's, so rendering it conditionally or in a loop changes the hook order and React throws, and its state belongs to the parent instead of the row. [Never call component functions directly](https://react.dev/reference/rules/react-calls-components-and-hooks#never-call-component-functions-directly)
- **A hook inside a callback or `try`.** A hook called in an event handler, in a `useMemo`, `useReducer` or `useEffect` callback, in a class component, or in a `try`/`catch`/`finally`. Failure: in an event handler or an effect React throws an invalid hook call when it runs; in a `useMemo` callback the hook runs only when the memo recomputes, so a render that reuses it throws "Rendered fewer hooks than expected"; in a reducer it runs only on renders that process a dispatch, so the first dispatch throws "Rendered more hooks than during the previous render"; in a `try`, a line that throws first skips the hook and shifts the order of the ones after it. [Only call hooks at the top level](https://react.dev/reference/rules/rules-of-hooks#only-call-hooks-at-the-top-level)
- **A hook chosen at run time.** A hook passed as a prop, picked from a map, or wrapped by a function that builds a new hook (`withLogging(useData)`), where which hook runs can change between renders. Failure: name the prop or state that switches it: the new hook reads the old one's state slots, or React throws on a changed hook count. A hook that is the same on every render of a mounted component is not a finding. [Don't dynamically use hooks](https://react.dev/reference/rules/react-calls-components-and-hooks#dont-dynamically-use-hooks)

## Effects that are not needed

- **State reset in an effect when the entity changes.** `useEffect(() => setDraft(''), [userId])`. This extends *Props copied into state* in `react.md`: report the two as one finding. Failure: one render shows the previous user's draft under the new user, and a field the effect forgets keeps the previous user's value, so a submit saves it to the new user's record. Give the component a `key` of the entity. [Resetting all state when a prop changes](https://react.dev/learn/you-might-not-need-an-effect#resetting-all-state-when-a-prop-changes)
- **A parent told through an effect.** A child that calls `onChange` or pushes fetched data up from an effect that watches its own state. Failure: the parent renders the old value first, the callback also fires on mount with no user action, and an inline callback in the deps can loop. Call both setters in the event handler, or lift the state or the fetch up. [Notifying parent components](https://react.dev/learn/you-might-not-need-an-effect#notifying-parent-components-about-state-changes) [Passing data to the parent](https://react.dev/learn/you-might-not-need-an-effect#passing-data-to-the-parent)
- **A chain of effects.** One effect sets state that triggers the next, which sets more. Failure: restoring saved or server state fires the chain again and overwrites what was just restored, and each link adds a render with inconsistent values. Compute during render and set the next state in the event handler. Effects that follow each other to synchronize with the network are not a finding. [Chains of computations](https://react.dev/learn/you-might-not-need-an-effect#chains-of-computations)
- **An external store copied into state.** An effect that subscribes to a browser API or a store (`navigator.onLine`, a media query, a global store) and mirrors it with `useState`. Failure: a change between the first render and the subscription is never seen, so the screen stays wrong until the next change. An effect that reads the current value again after subscribing does not have this gap. Use `useSyncExternalStore` (React 18+). [Subscribing to an external store](https://react.dev/learn/you-might-not-need-an-effect#subscribing-to-an-external-store)
- **`setState` during render with no guard.** A setter called in the component body with no condition that turns false after the update. Failure: React throws "Too many re-renders" and the tree unmounts. A guarded update of the same component's state is not a finding. [Adjusting some state when a prop changes](https://react.dev/learn/you-might-not-need-an-effect#adjusting-some-state-when-a-prop-changes)

## Actions, optimistic state and `use`

Apply these only on React 19 or later. Skip the section otherwise.

- **An expected failure thrown from an action.** A `useActionState` reducer that throws for a validation error or a 4xx response. Failure: React drops the actions still queued and rethrows to the nearest Error Boundary, so a rejected form submission replaces the screen with the error fallback and what the user typed is gone. Return the error as part of the state. [Handling errors](https://react.dev/reference/react/useActionState#handling-errors)
- **An action dispatched outside a Transition.** The function returned by `useActionState` called from an `onClick` or an effect, not inside `startTransition` or an `action` prop. Failure: `isPending` does not update, so a button disabled on it stays enabled and the user submits the same thing twice. [isPending not updating](https://react.dev/reference/react/useActionState#ispending-not-updating)
- **Action arguments in the wrong order.** An action passed to `useActionState` that takes the form data first. Failure: its first argument is the previous state, so `formData.get(...)` throws a TypeError on the first submit. TypeScript reports it when the types are real; look where they are `any` or the file is JavaScript. [Action cannot read form data](https://react.dev/reference/react/useActionState#action-cannot-read-form-data)
- **An optimistic update outside an Action.** A `useOptimistic` setter called outside an `action` prop and outside `startTransition`. Failure: the optimistic value flashes and reverts at once, with a warning. [Update outside a Transition](https://react.dev/reference/react/useOptimistic#an-optimistic-state-update-occurred-outside-a-transition-or-action)
- **A failed optimistic change with no message.** An action that updates optimistically, with no handling that tells the user when the request fails. Failure: the added or deleted item silently reverts, and the user believes it was saved. [Delete with error recovery](https://react.dev/reference/react/useOptimistic#optimistic-delete-with-error-recovery)
- **A success that never updates the base value.** The action saves on the server but nothing sets the state, revalidates or refetches what `useOptimistic` was given. Failure: the change appears, then turns back to the old value when the action ends. [How optimistic state works](https://react.dev/reference/react/useOptimistic#how-optimistic-state-works)
- **An absolute optimistic value for a relative change.** `setOptimistic(count + 1)` where the user can act again before the first action ends. Failure: where `count` is the base value, both clicks compute the same number, so two clicks show one. Pass an updater or use a reducer. [Stale optimistic values](https://react.dev/reference/react/useOptimistic#my-optimistic-updates-show-stale-values)
- **A promise created during render.** `use(fetch(url))`, or `use()` of any promise built in a Client Component's render, a `.then` chain included. Failure: each render makes a new promise, so the Suspense fallback keeps returning, the content may never appear and the request repeats. A promise from a Server Component, a loader or a cache is not a finding. [Uncached promise](https://react.dev/reference/react/use#uncached-promise-error)
- **`use` inside `try`/`catch`.** Failure: `use` suspends by throwing, so the `catch` swallows the suspension and shows the error branch while the data is still loading. Handle rejection with an Error Boundary. [Suspense exception](https://react.dev/reference/react/use#suspense-exception-error)

## Testing

- **An async query or interaction not awaited.** `findBy*`, `waitFor` or a `userEvent` call (version 14+) with no `await` or `return`. Failure: the test ends before the assertion runs, or `expect(screen.findByText('Saved')).toBeTruthy()` passes on the Promise itself, so it can stay green when "Saved" never appears. [Async methods](https://testing-library.com/docs/dom-testing-library/api-async)
- **A `waitFor` that cannot wait.** A callback that returns a boolean instead of throwing, such as `waitFor(() => screen.queryByText('Done') !== null)`. Failure: `waitFor` retries only on a throw, so it resolves at once and nothing is checked. Put an `expect` inside it. [waitFor](https://testing-library.com/docs/dom-testing-library/api-async#waitfor)
- **Absence asserted too early.** `expect(screen.queryByRole('alert')).not.toBeInTheDocument()` right after an action whose result arrives later. Failure: it passes before the error could render, so a request that does show the error stays green. Wait for the success state first, then assert the absence. [Types of queries](https://testing-library.com/docs/queries/about#types-of-queries)
- **An update outside `act`.** A test that renders or updates with `createRoot`, a timer or a direct state trigger without `await act(async () => ...)`. Failure: the assertion reads the DOM before React applied the update, so it is flaky or checks the old screen. Testing Library's `render`, `fireEvent` and async queries already wrap in `act`; those are not findings. [act](https://react.dev/reference/react/act)
- **An event on a detached container.** A hand-rolled test that renders into a `div` never added to `document`, then dispatches DOM events. Failure: react.dev says dispatching events works only with the container in the document, so a handler that never runs lets a "was not called" assertion pass whatever the code does. [Dispatching events in tests](https://react.dev/reference/react/act#dispatching-events-in-tests)
- **`fireEvent` doing what a user cannot.** An event fired at an element the user could not reach or edit, such as a change on a `readOnly` field or a click on something covered by `pointer-events: none`. Failure: the test passes for a flow that is broken in the browser. `userEvent` refuses what a user cannot do. [Differences from fireEvent](https://testing-library.com/docs/user-event/intro#differences-from-fireevent)
- **A query that can match another element.** `container.querySelector('button')`, a class selector or `getAllByRole(...)[0]` where the screen has several candidates. Failure: name the other element it matches, so the test keeps passing with the intended one missing or broken. [Query priority](https://testing-library.com/docs/queries/about#priority)
- **No cleanup between tests.** A setup where Testing Library's automatic cleanup cannot run (no global `afterEach`, such as Vitest without `globals: true`) and no setup file calls `cleanup`. Failure: the previous test's DOM stays, so a query finds its element and passes, or fails on two matches, depending on test order. [cleanup](https://testing-library.com/docs/react-testing-library/api#cleanup)
- **Removed `react-dom/test-utils` APIs.** On React 19, or in a diff that upgrades to it, an import of `Simulate`, `renderIntoDocument` or another removed API from `react-dom/test-utils`. Failure: they no longer exist, so those tests crash. `Simulate` only called the handler, so a rewrite to real events can change what passes. `act` is still exported there, deprecated in favour of `act` from `react`, and is not a finding. On React 18 nothing is removed. [react-dom/test-utils deprecation](https://react.dev/warnings/react-dom-test-utils)

## Not findings

Sound advice that cannot carry a finding on its own. Never report these, even
as a nit, unless they let a real defect pass; then that defect is the finding,
under the check above it falls under.

- Which query a test uses: `getByTestId` or `getByText` where `getByRole` would do. [Query priority](https://testing-library.com/docs/queries/about#priority)
- `fireEvent` instead of `userEvent` where a user could do the same thing, and where `userEvent.setup()` is called. [user-event](https://testing-library.com/docs/user-event/intro)
- Using `container` or `debug` from `render`, `renderHook` instead of a test component, or `rerender` instead of testing the parent. [React Testing Library API](https://testing-library.com/docs/react-testing-library/api)
- React Compiler diagnostics that only mean a component is left unoptimized, and a hook passed around as a value with no behaviour change. [eslint-plugin-react-hooks](https://react.dev/reference/eslint-plugin-react-hooks)
- `use` called in a condition or a loop: unlike a hook, React allows it. [use](https://react.dev/reference/react/use#use-promise)
