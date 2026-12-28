# Proposal for generic functions

This proposal is separate from the 0.1 grammar. Both compilers should continue to reject generic declarations until the rules and negative tests are adopted.

Begin with type parameters on functions and explicit specialization at the call site. Follow [Addendum 001 §3](../spec/C100-Addendum-001.md) after typed errors land. Start with explicit monomorphization and copyable, borrow-free values. A function such as `T id<T>(T x) { return x; }` could be called as `id::<u32>(42)`. Omit trait inference and overload resolution. Explicit arguments disambiguate comparisons and stop integer literals from changing the selected width. Require a unique module-qualified definition and reserve the double colon for specialization.

Check each body against its declared operations, then check concrete range, contract, layout and effect obligations at instantiation. An instantiation key includes declaration identity, argument types, effective contracts, dependency revisions, target and runtime ABI. Never share a proof across widths without a width-independent derivation. Permit direct recursion through an existing identical instance. Reject cycles that grow the type argument, cap expansion depth and report the instantiation stack.

Before accepting this extension, test signed and unsigned extrema, invalid concrete operations, imported name collisions, recursive expansion, stale specialization after a contract edit and equivalent interpreter and native behavior. Measure code size for repeated instantiations before selecting an object cache policy. Leave generic records, lifetime parameters and higher-kinded types to separate proposals.
