---
name: jobsearch-engineering-standards
description: Apply the jobsearch project's engineering standards for every implementation, refactor, bug fix, review, or documentation change. Use to maintain object-oriented boundaries, modular code, non-duplicated functionality, focused comments, appropriate tests, and an accurate README.
---

# Jobsearch Engineering Standards

## Overview

Preserve a clear, maintainable architecture while making the smallest complete change that satisfies the request. Treat the repository's `AGENTS.md` as the project-specific source of truth; apply its safety and architecture rules in addition to this skill.

## Required Workflow

1. Inspect the relevant code, tests, configuration, and existing APIs before editing. Identify the owning layer and look for an existing implementation to extend.
2. State only necessary assumptions, then implement the smallest cohesive change. Do not add speculative features or duplicate a capability already present in the codebase.
3. Run focused validation appropriate to the change. Add or update focused tests when behavior changes, bug fixes are made, or a new branch of logic is introduced.
4. Update `README.md` when the project structure, developer workflow, configuration, public API, or user-facing behavior changes. Keep the documented structure aligned with the repository.
5. Report changed files, verification performed, and any intentionally untested dependency or limitation.

## Design and Structure Rules

- Keep responsibilities explicit. Place ATS-specific behavior in its adapter, orchestration in orchestration modules, persistence in storage modules, and frontend API/state/rendering/event responsibilities in their existing layers.
- Prefer extending an existing abstraction or shared helper over creating a parallel pathway. Search for behavior, types, and call sites before introducing a new module, class, endpoint, or utility.
- Design methods and classes for reuse when they represent a stable, coherent responsibility: give them clear inputs, minimal dependencies, and a focused public interface. Extract shared behavior once it is genuinely common, but do not introduce premature abstractions for a single local use.
- Use object-oriented design for stateful domain behavior, collaborating services, and replaceable integrations: give each class one coherent responsibility, use constructor injection for dependencies, and expose a small public interface.
- Keep stateless, local transformations as focused functions. Do not create classes solely to wrap a single function, and do not split a coherent small change into files without a meaningful ownership or reuse boundary.
- Extract an independently testable, reusable, or conceptually distinct method or module. Avoid large methods that mix parsing, policy, I/O, and presentation.
- Preserve directional dependencies and existing public interfaces unless the requested change explicitly requires an API change. Avoid circular imports and hidden global state.

## Readability and Documentation Rules

- Use descriptive names, small cohesive units, and straightforward control flow. Prefer clear code over clever compression.
- Write comments for intent, invariants, non-obvious constraints, external-system quirks, and reasons behind a decision. Do not add comments that merely restate code.
- Add concise docstrings where a public class, complex method, or non-obvious input/output contract benefits from one.
- Keep naming and style consistent with `AGENTS.md`: Python uses PEP 8-oriented `snake_case` and `PascalCase`; frontend JavaScript uses `camelCase` and its established module boundaries.

## Project Safety Checks

- Preserve the crawler's canonical-URL deduplication boundary and the `jobs.applied` field during database upserts.
- Never place credentials, personal profiles, generated results, or database dumps under version control.
- Isolate tests that require live crawlers, MySQL, or Playwright; favor deterministic unit tests for normal development work.
