# Refactoring moves for TypeScript and React

Each move says how to do it in small, green steps, and how to check it stayed
a refactor. Run the typecheck and the tests after every step.

- **Rename a symbol.** Use the editor's or the language server's rename, not
  search-and-replace; it updates imports, re-exports and type references
  together. Check: the typecheck passes, and `callers.py <old name>` finds no
  file outside comments and strings you meant to keep.
- **Rename or move a file.** Move it with the editor so imports update; keep
  the old path as a re-export (`export * from "./new"`) when other packages
  import it, and remove that only in a later change. Check: the typecheck
  and the build pass, and no import path points at the old file.
- **Change an exported signature (expand and contract).** Add the new
  parameter as optional or add a new function beside the old one, move
  callers over one at a time, then remove the old form. Check: every step
  type-checks on its own, and `callers.py` finds no caller of the old form
  before you remove it.
- **Extract a function.** Copy the block into a new function with its free
  variables as parameters and an explicit return type, then replace the
  block with a call. Check: the tests that pinned the block still pass, and
  the new function's return type is declared, not inferred as `any`.
- **Extract a custom hook.** Move a group of related `useState`,
  `useEffect` and handlers into `useSomething()` that returns what the
  component used; keep the order of hook calls. Check: the component renders
  the same in its tests, and the hook's effects keep the same dependencies.
- **Split a component.** Move one part of the JSX and the state only it uses
  into a child component, passing the rest as props. Check: the rendered
  output in tests is the same, and no state moved that a sibling still reads.
- **Move code across the Server and Client boundary.** Keep data fetching in
  a Server Component and pass serializable props to a small `"use client"`
  child; move `"use client"` down, never up, so less ships to the browser.
  Check: the build passes, nothing non-serializable crosses as a prop, and
  `server-only` modules aren't imported from client files.
- **Replace a conditional chain with a discriminated union.** Add a `kind`
  field to each variant, switch on it with a `never` check in the default.
  Check: the typecheck fails if you delete a case, and the pinned tests pass.
- **Introduce a seam for testing.** Pass a dependency (a clock, a client, a
  repository) as a parameter with the current one as default, so a test can
  supply its own. Check: production callers didn't change, and a test now
  supplies the fake.
- **Split a module.** Move one group of exports to a new file and re-export
  them from the old one; move importers over; then drop the re-export. Check:
  no circular import appears (the build or `madge --circular` if the repo
  has it), and the typecheck passes at each step.
- **Remove dead code.** Confirm it's unused with `callers.py` and the
  typecheck after deleting, and that no framework file convention, dynamic
  import or package export reaches it. Check: the typecheck, tests and build
  pass, and the package's public exports didn't change unless planned.
- **Inline a needless abstraction.** Replace the wrapper's calls with its
  body one call site at a time, then delete it. Check: `callers.py` finds no
  remaining caller and the tests pass after each site.
