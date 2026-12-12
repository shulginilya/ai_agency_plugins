# eve practices

Load this when `stack.py` reports eve, Vercel's framework for durable AI
agents in TypeScript. Each practice says what to do, why, and how to check it
in the code you wrote. They follow the eve docs; the installed version's own
docs are in `node_modules/eve/docs/`, and `AGENTS.md` at the project root
holds the project's authoring rules: read both before planning, and prefer
them where they differ from this list.

## Project and files

- **Start a new agent with `eve init`, never by hand.** Run
  `npx eve@latest init <name> --non-interactive` (or `init .` in an existing
  project). Why: it writes `package.json`, `tsconfig.json`, the starter
  `agent/` files and `AGENTS.md`, and installs docs matched to the version.
  Check: a new eve project came from `eve init`, and its `AGENTS.md` was read.
- **Put each capability at the path eve discovers it from.** Tools in
  `agent/tools/<name>.ts`, connections in `agent/connections/`, skills in
  `agent/skills/`, subagents in `agent/subagents/<name>/`, shared code in
  `agent/lib/`. The file path is the name the model sees. Why: eve derives
  names and wiring from paths; a file elsewhere is never loaded, and a
  misnamed one gives the model a confusing tool name. Check: `eve info` lists
  every file you added, with no diagnostics.
- **Export `defineAgent(...)` from every `agent.ts`, and set `model` there.**
  Why: the build rejects a plain object, and `model` is required once
  `agent.ts` exists. Check: each `agent.ts` default-exports `defineAgent` with
  a model; each subagent's also has a `description`.
- **Keep tests beside the code as `*.test.ts`, and evals in `evals/` beside
  `agent/`.** Why: eve skips `*.test.*`, `*.spec.*` and `__tests__/` during
  discovery, and the docs place evals beside `agent/`, not inside it. Check:
  no test or eval file sits where eve would register it.

## Instructions, skills and context

- **Keep `instructions.md` short: the role, tone and standing rules only.**
  Move procedures into skills, which load only when used. Why: instructions go
  on every model call, so their length is paid on every step and crowds the
  context. Check: a new multi-step procedure is a skill, not a paragraph in
  the instructions.
- **Give every skill a `description` written as the task that triggers it.**
  Why: the model sees only the description when choosing; a missing one falls
  back to the body's first line, which is a weak hint. Check: each new skill
  has a `description` that says when to load it.
- **Seed files into the sandbox instead of pasting them into prompts.** Put
  them under `agent/sandbox/workspace/` and let the model read them with its
  file tools. Why: a pasted file tree or dataset fills the context on every
  call. Check: no instruction or tool output carries a large file or dataset.

## Tools

- **Define each tool with `defineTool`: a model-facing `description`, an
  `inputSchema` (zod), and `execute`.** Use `z.object({})` for no input. Why:
  eve validates the input before `execute`, and the description is how the
  model knows when to call it. Check: each new tool has all three, and the
  schema bounds strings and numbers (`min`, `max`, enums).
- **Return JSON-serializable, minimal output, and never secrets.** Convert
  `Date`, `Map`, `Set` and cyclic values; filter, minimize and redact personal
  or sensitive data; use `toModelOutput` to shrink what the model sees. Why:
  output enters the model's context and history, and non-JSON values break.
  Check: a new tool returns plain data with only the fields the task needs.
- **Retry inside a tool only when the operation is safe to repeat.** eve never
  retries a tool itself; for a write, make it idempotent with a key or report
  the error so the model can decide. Why: the model can call again with a new
  call ID, so an in-tool retry doesn't protect a write from running twice.
  Check: a new write tool is idempotent or doesn't retry, and its errors tell
  the model what to do next.
- **Gate sensitive and irreversible tools on human approval.** Set
  `approval: always()` (or `once()`, or an input-dependent policy) from
  `eve/tools/approval`. Omitted approval behaves like `never()`. Why: by
  default tools run without asking, and the docs say not to rely on model
  behavior to prevent irreversible actions. Check: every new tool that pays,
  deletes, sends, publishes or changes another system has an approval policy.

## Connections, subagents and sandbox

- **Reach external services through connections, with credentials the model
  never sees.** One file per service in `agent/connections/` with its `auth`;
  a dynamic connection with `auth` also sets a stable, non-secret
  `instanceKey` per account or tenant. Why: the connection holds the token
  outside the conversation, and dynamic connections that share an
  `instanceKey` mix tenants' tokens. Check: no API key appears in a tool's
  code, instructions or output; each authenticated dynamic connection sets a
  distinct `instanceKey`.
- **Give a subagent everything it needs in its `message`, and nothing
  sensitive it doesn't.** A declared subagent inherits nothing from the root:
  it has only its own folder's tools, connections and instructions. Why: the
  child never sees the parent's conversation, and delegation is not an
  approval boundary. Check: each subagent call passes a self-contained message,
  and sensitive tools keep their own approval wherever they can be called.
- **Restrict the sandbox's network when it runs untrusted code.** Open it with
  `networkPolicy: "deny-all"` or a domain allowlist on providers that support
  it. Why: the default sandbox egress is not deny-all. Check: a sandbox that
  runs model-written or user-supplied code has a network policy.

## Security, evals and deployment

- **Authorize routes and sessions, and every call on its own.** Keep the
  route auth policy (Vercel OIDC by default on Vercel) or set one for
  self-hosting; check the caller's rights in each tool. Why: a remembered
  approval is consent, not authorization, and the default policy rejects
  browser traffic only in production. Check: new routes or channels have an
  auth policy, and new tools check the caller's access to the resource.
- **Cover new behavior with evals.** Add `.eval.ts` files under `evals/` that
  gate on what must hold (`t.calledTool`, `t.calledSkill`, the reply), use
  `mockModel` for deterministic runs, and run `eve eval`. Why: agent behavior
  changes with prompts and models, and a unit test of a tool doesn't catch it.
  Check: a new tool, skill or instruction change comes with an eval that
  fails without it.
- **Keep secrets in the deployment environment and the bundle small.** Model
  access uses Vercel OIDC or `AI_GATEWAY_API_KEY`; route-auth secrets live in
  environment variables; heavy dependencies stay out of the agent bundle. Why:
  secrets in source or build output leak, and a large bundle slows every cold
  start. Check: no credential in the repo, and new dependencies are needed by
  the agent at runtime.
