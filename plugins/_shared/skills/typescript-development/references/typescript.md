# TypeScript practices

Load this when `stack.py` reports TypeScript. Each practice says what to do,
why, and how to check it in the code you wrote. Follow the repository's own
config and conventions first; where they are silent, follow these.

## Compiler settings

- **Build under the strictness the repo has, and never loosen it.** Don't
  turn off `strict`, `strictNullChecks` or `noImplicitAny`, or add a
  per-file escape, to make your change compile. Why: the flags are the
  team's contract; loosening one hides the bug in your change and every later
  one. Check: `git diff` touches no `tsconfig*.json` flag, and your typecheck
  passes with the existing config.
- **Prefer `noUncheckedIndexedAccess` behaviour in your own code even when the
  flag is off.** Treat `arr[i]` and `record[key]` as possibly undefined. Why:
  without the flag tsc types every index as present, and a missing key is a
  run-time `undefined`. Check: every indexed read you added is narrowed (`if`,
  `??`, `.at()` with a check) before use.
- **Match the module system the package declares.** `"type": "module"` means
  ESM: use `import`, file extensions where `moduleResolution` is `nodenext`,
  and `import.meta` in place of `__dirname`. Why: a CommonJS habit in an ESM
  package compiles and then fails to resolve at run time. Check: new imports
  follow the pattern of neighbouring files, and the build or the tests import
  the new module.
- **Use `import type` for type-only imports** where the repo uses
  `verbatimModuleSyntax` or `isolatedModules`. Why: a value import of a type
  is either an emit error or a side-effect import the bundler keeps. Check:
  the typecheck passes and the lint rule for consistent type imports, if the
  repo has it, is clean.

## Types that tell the truth

- **Validate data at every boundary, then trust the type inside.** Request
  bodies, query strings, `JSON.parse`, env vars, `fetch` responses, files,
  message queues: parse them with the repo's validator (zod, valibot, a type
  guard) into a typed value. Why: a type annotation on untrusted data is a
  claim nothing checks; the bug shows up far from the boundary. Check: no
  `as SomeType` on parsed or fetched data; each boundary you added has a test
  with malformed input.
- **Don't write `any`.** Use `unknown` and narrow it, a generic, or a precise
  union. Why: `any` switches checking off for everything it touches and
  spreads through inference. Check: `git diff` adds no `any`, `as any` or
  `as unknown as`.
- **Narrow, don't assert.** Prefer type guards, `in`, `instanceof`,
  discriminant checks and `satisfies` to `as` and the non-null `!`. Why: an
  assertion is a promise to the compiler that the run time can break. Check:
  each `as` or `!` you added has a comment saying why it holds, or is gone.
- **Use `satisfies` to check a literal against a type without widening it.**
  Why: `const config: Config = {...}` loses the literal keys; `satisfies`
  keeps them and still catches typos. Check: config objects, route maps and
  lookup tables you added use `satisfies` where their exact keys matter.
- **Catch `unknown`, not `Error`.** Narrow with `instanceof Error` before
  reading `.message`. Why: anything can be thrown, and `useUnknownInCatchVariables`
  is on under `strict`. Check: every `catch (e)` you added narrows `e` before
  using it.
- **Type the return of exported functions.** Why: an inferred return type
  changes silently when the body changes, and every caller changes with it.
  Check: exported functions and public methods you added declare a return
  type.

## Modelling

- **Make impossible states unrepresentable.** Use a discriminated union
  (`{status: "loading"} | {status: "ok", data} | {status: "error", error}`)
  instead of several optional fields. Why: `loading && error` both set is a
  state no code handles. Check: no new type has two or more optional fields
  that are only valid together.
- **Handle every case of a union exhaustively.** End a `switch` on a
  discriminant with a `never` check (`const _exhaustive: never = value`). Why:
  when a member is added later, tsc points at every place that must handle it.
  Check: each `switch` or `if` chain you wrote on a union has the `never` branch.
- **Prefer `as const` objects or string-literal unions to `enum`.** Follow the
  repo if it uses enums. Why: enums emit run-time code, numeric ones accept
  any number, and `erasableSyntaxOnly` / type stripping can't run them. Check:
  no new `enum` unless the file already uses them.
- **Brand IDs and units that must not mix.** `type UserId = string & {__brand:
  "UserId"}`. Why: two string IDs swapped in a call compile fine and corrupt
  data. Check: functions you added that take two or more IDs of different
  entities use distinct types.
- **Keep types close to their use and export only what callers need.** Why:
  a shared `types.ts` grows into a dependency of everything. Check: new types
  live in the module that owns them; the exported surface is what other files
  import.
- **Use `readonly` for data you don't mean to mutate.** `readonly T[]`,
  `Readonly<T>` for props and config. Why: it turns an accidental mutation of
  shared state into a compile error. Check: parameters your functions don't
  mutate are typed `readonly`.

## Generics and utilities

- **Add a type parameter only when it links two positions.** Why: a generic
  used once is `unknown` with extra steps, and it invites callers to pass an
  explicit wrong type. Check: each type parameter you added appears in at
  least two places (two parameters, or a parameter and the return).
- **Derive types instead of repeating them.** `Pick`, `Omit`,
  `ReturnType`, `Parameters`, `z.infer`, `typeof` an `as const` object. Why: a
  hand-copied type drifts from its source. Check: no new type duplicates the
  fields of another one.

## Tests and tooling

- **Test behaviour, and type-test only the types that are the product.**
  Use `expectTypeOf` or `@ts-expect-error` tests for a library's public types.
  Why: run-time tests don't catch a public type that got wider. Check: a change
  to an exported generic or overload comes with a type test.
- **Don't silence errors with `@ts-ignore`.** Use `@ts-expect-error` with a
  reason when you must. Why: `@ts-expect-error` fails once the error is gone,
  `@ts-ignore` hides the next one too. Check: `git diff` adds no `@ts-ignore`
  or `@ts-nocheck`; each `@ts-expect-error` has a reason after it.
- **Run the typecheck as its own step.** Most test runners and bundlers strip
  types without checking them (Vitest, esbuild, swc, Node's type stripping).
  Why: green tests say nothing about type errors. Check: the `typecheck`
  command from `stack.py` ran and passed, separately from the tests.
