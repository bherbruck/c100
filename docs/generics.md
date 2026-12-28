# Proposal for generic functions

This proposal is separate from the 0.1 grammar. Both compilers should continue to reject generic declarations until the rules and negative tests are adopted.

Begin with type parameters on functions and explicit specialization at the call site. Restrict the first constraint to copyable integers. A function such as `T min<T: integer>(T a, T b)` could be called as `min::<u32>(x, y)`. Explicit arguments disambiguate comparisons and stop integer literals from changing the selected width. Require a unique module-qualified definition and reserve the double colon for specialization.

Check each body against its declared operations, then check concrete range, contract, layout and effect obligations at instantiation. An instantiation key includes declaration identity, argument types, effective contracts, dependency revisions, target and runtime ABI. Never share a proof across widths without a width-independent derivation. Reject cycles that grow the type argument, cap expansion depth and report the instantiation stack.

Before accepting this extension, test signed and unsigned extrema, unsatisfied constraints, imported name collisions, recursive expansion, stale specialization after a contract edit and equivalent interpreter and native behavior. Measure code size for repeated instantiations before selecting an object cache policy. Leave generic records, lifetime parameters and higher-kinded types to separate proposals.
