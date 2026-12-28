# Proposal for typed macros

This is a design proposal outside the 0.1 grammar. Existing compiler directives keep their present meaning.

Start with expression macros that accept checked expressions and return one typed expression. Each argument is evaluated once in source order and bound to a fresh compiler-generated identity. Private names resolve in the defining module. Names passed as arguments retain their caller bindings. The expansion has no access to raw source text, ambient files, network, process state, wall clock or user credentials.

Run expansion before effect and ownership checking and keep both definition and invocation spans on each generated node. A macro that duplicates an owner, hides a mutable loan, changes an effect or introduces an unresolved mandatory theorem fails at the invocation. Bound evaluation steps, nesting and generated node count independently. Invalidate expansions on macro body, interface, argument type or visible dependency changes.

Acceptance tests should show that a caller's same-named local remains untouched, an argument with an observable effect runs once, a guard remains in a skipped branch, recursion is bounded, diagnostic origins survive lowering and clean and incremental expansion agree. Defer declaration-generating macros and general compile-time execution until deterministic dependency tracking is available.
