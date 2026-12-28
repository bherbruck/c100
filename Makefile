CC ?= cc
CFLAGS ?= -O2 -g
WARN = -std=c99 -Wall -Wextra -Wpedantic
SANFLAGS = -O1 -g -fno-omit-frame-pointer -fno-pie -fsanitize=address,undefined -fno-sanitize-recover=all
SOURCES := $(filter-out bootstrap/host.c,$(wildcard bootstrap/*.c)) runtime/trap.c runtime/task.c
OBJECTS := $(patsubst %.c,build/obj/%.o,$(SOURCES))
SANOBJECTS := $(patsubst %.c,build/san/%.o,$(SOURCES))
RUNTIME := build/runtime.o build/host.o build/shared.o build/task.o

.SUFFIXES:
.DELETE_ON_ERROR:
.PHONY: all clean test FORCE
all: build/c100

build build/obj/bootstrap build/obj/runtime build/san/bootstrap build/san/runtime:
	mkdir -p $@

# Make compares timestamps, so record the effective commands too. Keep the
# old stamp when nothing changed. A source removal must still trigger a link.
quote = '$(subst ','"'"',$(1))'
COMPILE = $(CC) $(CPPFLAGS) $(CFLAGS) $(WARN)
SANCOMPILE = $(CC) $(CPPFLAGS) $(WARN) $(SANFLAGS)
DRIVER := $(shell command -v $(firstword $(CC)))
LINK_INPUTS := $(LDFLAGS) $(SOURCES)
ifneq ($(file <build/.compile),$(DRIVER) $(COMPILE))
build/.compile: FORCE
endif
ifneq ($(file <build/.sancompile),$(DRIVER) $(SANCOMPILE))
build/.sancompile: FORCE
endif
ifneq ($(file <build/.link),$(LINK_INPUTS))
build/.link: FORCE
endif
build/.compile: $(DRIVER) | build
	@printf '%s\n' $(call quote,$(DRIVER) $(COMPILE)) > $@
build/.sancompile: $(DRIVER) | build
	@printf '%s\n' $(call quote,$(DRIVER) $(SANCOMPILE)) > $@
build/.link: | build
	@printf '%s\n' $(call quote,$(LINK_INPUTS)) > $@

# Every translation unit owns its object and dependency file. The interpreter,
# sanitizer and native runtime variants have distinct preprocessor settings.
$(OBJECTS): build/obj/%.o: %.c build/.compile Makefile | build/obj/bootstrap build/obj/runtime
	$(COMPILE) -DC100_INTERPRETER -MMD -MP -c $< -o $@

$(SANOBJECTS): build/san/%.o: %.c build/.sancompile Makefile | build/san/bootstrap build/san/runtime
	$(SANCOMPILE) -DC100_INTERPRETER -MMD -MP -c $< -o $@

build/host.o: runtime_define = -DC100_HOST
build/shared.o: runtime_define = -DC100_SHARED
$(RUNTIME): build/.compile Makefile | build
build/runtime.o build/host.o build/shared.o: runtime/trap.c
	$(COMPILE) $(runtime_define) -fPIC -MMD -MP -c $< -o $@

build/task.o: runtime/task.c
	$(COMPILE) -fPIC -MMD -MP -c $< -o $@

# Recover a missing dependency file by rebuilding its corresponding object.
DEPS := $(OBJECTS:.o=.d) $(SANOBJECTS:.o=.d) $(RUNTIME:.o=.d)
PRESENT := $(wildcard $(DEPS))
MISSING := $(filter-out $(PRESENT),$(DEPS))
$(MISSING:.d=.o): FORCE
-include $(PRESENT)

# The PIC runtime objects must be beside each compiler, but are only linked
# into programs it generates.
build/c100: $(OBJECTS) build/.link | $(RUNTIME)
	$(CC) $(CFLAGS) $(OBJECTS) $(LDFLAGS) -ldl -lm -o $@

build/c100-sanitize: $(SANOBJECTS) build/.link | $(RUNTIME)
	$(CC) $(SANFLAGS) -no-pie $(SANOBJECTS) $(LDFLAGS) -ldl -lm -o $@

TEST_CC ?= build/c100

test: all
	$(TEST_CC) package --check-manifest
	python3 tools/test_manifest.py $(TEST_CC)
	python3 tools/test_dist.py $(TEST_CC)
	$(TEST_CC) test --lint
	$(TEST_CC) test
	python3 tools/test_accept.py $(TEST_CC)
	python3 tools/test.py --lint
	python3 tools/test.py --compiler $(TEST_CC)
	python3 tools/test_driver.py $(TEST_CC)
	python3 tools/test_syntax.py $(TEST_CC)
	python3 tools/test_sema.py $(TEST_CC)
	python3 tools/test_live.py $(TEST_CC)
	python3 tools/test_watch.py $(TEST_CC)
	python3 tools/test_session.py $(TEST_CC)
	python3 tools/test_auto_session.py $(TEST_CC)
	python3 tools/test_bench.py $(TEST_CC)
	python3 tools/test_semantic_cache.py $(TEST_CC)
	python3 tools/test_nested_cache.py $(TEST_CC)
	python3 tools/test_patch.py $(TEST_CC)
	python3 tools/test_extend.py $(TEST_CC)
	python3 tools/test_build_cache.py $(TEST_CC)
	python3 tools/test_lock.py $(TEST_CC)
	python3 tools/test_project_check.py $(TEST_CC)
	python3 tools/test_project_format.py $(TEST_CC)
	python3 tools/test_project_doc.py $(TEST_CC)
	python3 tools/test_project_coverage.py $(TEST_CC)
	python3 tools/test_project_prove.py $(TEST_CC)
	python3 tools/test_ci.py $(TEST_CC)
	python3 tools/test_project_entry.py $(TEST_CC)
	python3 tools/test_project_watch.py $(TEST_CC)
	python3 tools/test_project_session.py $(TEST_CC)
	python3 tools/test_project_bench.py $(TEST_CC)
	python3 tools/test_project_fuzz.py $(TEST_CC)
	python3 tools/test_project_lsp.py $(TEST_CC)
	python3 tools/test_fuzz_campaign.py $(TEST_CC)
	python3 tools/test_rebuild_sanitize.py $(TEST_CC)
	python3 tools/test_project_lock.py $(TEST_CC)
	python3 tools/test_abi.py $(TEST_CC)
	python3 tools/test_parallel.py $(TEST_CC)
	python3 tools/test_parallel_map.py $(TEST_CC)
	python3 tools/test_parallel_try_map.py $(TEST_CC)
	python3 tools/test_network.py $(TEST_CC)
	python3 tools/test_network_programs.py $(TEST_CC)
	python3 tools/test_network_deadlines.py $(TEST_CC)
	python3 tools/test_interop.py $(TEST_CC)
	python3 tools/test_imports.py $(TEST_CC)
	python3 tools/test_c_object.py $(TEST_CC)
	python3 tools/test_callbacks.py $(TEST_CC)
	python3 tools/test_service.py $(TEST_CC)
	python3 tools/test_examples.py $(TEST_CC)
	python3 tools/test_mcp.py $(TEST_CC)
	python3 tools/test_lsp.py $(TEST_CC)
	$(CC) $(CFLAGS) $(WARN) -Ibootstrap -ffunction-sections -Wl,--gc-sections tools/test_arena.c bootstrap/source.c -o build/test-arena
	build/test-arena
	$(CC) $(CFLAGS) $(WARN) -Ibootstrap -ffunction-sections -Wl,--gc-sections tools/test_watch_events.c bootstrap/watch.c bootstrap/source.c -o build/test-watch-events
	build/test-watch-events
	python3 tools/test_discovery.py $(TEST_CC)
	python3 tools/test_format.py $(TEST_CC)
	python3 tools/test_doc.py $(TEST_CC)
	python3 tools/test_package.py $(TEST_CC)
	python3 tools/test_gzip.py $(TEST_CC)
	python3 tools/test_package_gzip.py $(TEST_CC)
	python3 tools/test_proof.py $(TEST_CC)
	python3 tools/test_interval.py $(TEST_CC)
	python3 tools/test_certificate.py $(TEST_CC)
	python3 tools/test_order_certificate.py $(TEST_CC)
	python3 tools/test_selection_certificate.py $(TEST_CC)
	python3 tools/test_scan_certificate.py $(TEST_CC)
	python3 tools/test_bisect_certificate.py $(TEST_CC)
	python3 tools/test_affine_certificate.py $(TEST_CC)
	python3 tools/test_predicate_certificate.py $(TEST_CC)
	python3 tools/test_map_certificate.py $(TEST_CC)
	python3 tools/test_prefix_certificate.py $(TEST_CC)
	python3 tools/test_fold_certificate.py $(TEST_CC)
	python3 tools/test_window_certificate.py $(TEST_CC)
	python3 tools/test_fill_certificate.py $(TEST_CC)
	python3 tools/test_compare_certificate.py $(TEST_CC)
	python3 tools/test_equal_certificate.py $(TEST_CC)
	python3 tools/test_read_certificate.py $(TEST_CC)
	python3 tools/test_write_certificate.py $(TEST_CC)
	python3 tools/test_certificate_coverage.py $(TEST_CC)
	python3 tools/test_certificate_matrix.py $(TEST_CC)
	python3 tools/test_byte_certificate.py $(TEST_CC)
	python3 tools/test_call_certificate.py $(TEST_CC)
	python3 tools/test_proof_cache.py $(TEST_CC)
	python3 tools/test_live_certificate.py $(TEST_CC)
	python3 tools/test_proof_jobs.py $(TEST_CC)
	python3 tools/test_derive_jobs.py $(TEST_CC)
	python3 tools/test_build_certificate.py $(TEST_CC)
	python3 tools/test_certificate_set.py $(TEST_CC)
	python3 tools/test_inventory.py $(TEST_CC)
	python3 tools/test_numerical_profile.py
	python3 tools/test_literals.py $(TEST_CC)
	python3 tools/test_float.py $(TEST_CC)
	python3 tools/test_float_live.py $(TEST_CC)
	python3 tools/test_float_proofs.py $(TEST_CC)
	python3 tools/test_float_madd.py $(TEST_CC)
	python3 tools/test_float_dependencies.py $(TEST_CC)
	python3 tools/test_float_snapshot.py $(TEST_CC)
	python3 tools/test_float_runtime.py
	$(CC) $(CFLAGS) $(WARN) -DC100_INTERPRETER tools/test_strict.c runtime/trap.c -lm -o build/test-strict
	build/test-strict
	python3 tools/test_ieee.py $(TEST_CC)
	python3 tools/test_decimal.py $(TEST_CC)
	python3 tools/test_rounding.py $(TEST_CC)
	python3 tools/test_developer.py $(TEST_CC)
	python3 tools/test_intervals.py $(TEST_CC)
	python3 tools/test_extension_syntax.py $(TEST_CC)
	python3 tools/test_extension_sema.py $(TEST_CC)
	python3 tools/test_extension_flow.py $(TEST_CC)
	python3 tools/test_generics.py $(TEST_CC)
	python3 tools/test_borrowed.py $(TEST_CC)
	python3 tools/test_core.py $(TEST_CC)
	python3 tools/test_small_moves.py $(TEST_CC)
	python3 tools/test_core_cast.py $(TEST_CC)
	python3 tools/test_leaf.py $(TEST_CC)
	python3 tools/test_compact.py $(TEST_CC)
	python3 tools/test_large_frame.py $(TEST_CC)
	python3 tools/test_combined.py $(TEST_CC)
	python3 tools/test_recursion.py $(TEST_CC)
	python3 tools/test_packed.py $(TEST_CC)
	python3 tools/test_buffer_ranges.py
	python3 tools/test_reach.py $(TEST_CC)
	python3 tools/test_reduction.py $(TEST_CC)
	python3 tools/test_move_object.py $(TEST_CC)
	python3 tools/test_transform.py $(TEST_CC)
	python3 tools/test_target.py $(TEST_CC)
	python3 tools/test_mem.py $(TEST_CC)
	python3 tools/test_io.py $(TEST_CC)
	python3 tools/test_utf8.py $(TEST_CC)
	python3 tools/test_csv.py $(TEST_CC)
	python3 tools/test_json.py $(TEST_CC)
	python3 tools/test_json_document.py $(TEST_CC)
	python3 tools/test_json_members.py $(TEST_CC)
	python3 tools/test_json_encode.py $(TEST_CC)
	python3 tools/test_json_pointer.py $(TEST_CC)
	python3 tools/test_position.py $(TEST_CC)
	python3 tools/test_async.py $(TEST_CC)
	python3 tools/test_async_sema.py $(TEST_CC)
	python3 tools/test_async_metadata.py $(TEST_CC)
	python3 tools/test_schedule.py $(TEST_CC)
	python3 tools/test_explore.py $(TEST_CC)
	python3 tools/test_stdin.py $(TEST_CC)
	python3 tools/test_input_file.py $(TEST_CC)
	python3 tools/test_stream.py $(TEST_CC)
	python3 tools/test_channels.py $(TEST_CC)
	python3 tools/test_async_helpers.py $(TEST_CC)
	python3 tools/test_clock.py $(TEST_CC)
	python3 tools/test_http.py $(TEST_CC)
	python3 tools/test_compress.py $(TEST_CC)
	python3 tools/test_chunked.py $(TEST_CC)
	python3 tools/test_ws.py $(TEST_CC)
	python3 tools/test_url.py $(TEST_CC)
	python3 tools/test_base64.py $(TEST_CC)

.PHONY: sanitize
sanitize: all build/c100-sanitize
	ASAN_OPTIONS=detect_leaks=1 $(MAKE) test TEST_CC=build/c100-sanitize

clean:
	$(RM) -r build

.PHONY: bootstrap
bootstrap: all
	python3 tools/bootstrap.py
	python3 tools/test_accept.py build/c100 --stages
	python3 tools/test_seed_types.py
	python3 tools/test_seed_flow.py
	python3 tools/test_seed_contracts.py
	python3 tools/test_seed_invariants.py
	python3 tools/test_seed_effects.py
	python3 tools/test_seed_effect_sets.py
	python3 tools/test_seed_callable_fields.py
	python3 tools/test_seed_lambdas.py
	python3 tools/test_seed_borrowed.py
	python3 tools/test_seed_lock.py
	python3 tools/test_seed_constants.py
	python3 tools/test_seed_ownership.py
	python3 tools/test_seed_aggregate_ownership.py
	python3 tools/test_seed_projected_loans.py
	python3 tools/test_seed_projected_views.py
	python3 tools/test_seed_projected_proofs.py
	python3 tools/test_seed_tagged_ownership.py
	python3 tools/test_seed_propagation.py
	python3 tools/test_seed_loan_captures.py
	python3 tools/test_seed_slice_captures.py
	python3 tools/test_seed_async.py
	python3 tools/test_seed_async_callbacks.py
	python3 tools/test_seed_async_expressions.py
	python3 tools/test_seed_float.py
	python3 tools/test_seed_float_proofs.py
	python3 tools/test_seed_madd.py
	python3 tools/test_seed_imports.py
	python3 tools/test_seed_exports.py
	python3 tools/test_callbacks.py build/stage3
	for stage in 1 2 3; do python3 tools/test_c_object.py build/stage$$stage || exit 1; done
	python3 tools/test_seed_parallel_map.py
	python3 tools/test_clock.py build/c100 --stages
	python3 tools/test_tcp.py build/c100
	python3 tools/test_async_project.py build/c100
	python3 tools/test_task_fifo.py
	python3 tools/test_seed_callbacks.py
	python3 tools/test_seed_widths.py
	python3 tools/test_seed_wide.py
	python3 tools/test_seed_modules.py
	python3 tools/test_seed_library.py
	python3 tools/test_seed_termination.py
	python3 tools/test_seed_decreases.py
	python3 tools/test_seed_remainders.py
	python3 tools/test_seed_mem.py
	python3 tools/test_seed_tags.py
	python3 tools/test_seed_io.py
	python3 tools/test_seed_unicode.py
	python3 tools/test_seed_binary.py
	python3 tools/test_seed_base64.py
	python3 tools/test_seed_url.py
	python3 tools/test_seed_assert.py
	python3 tools/test_seed_compress.py
	python3 tools/test_seed_transform.py
	python3 tools/test_seed_ws.py
	python3 tools/test_seed_json.py
	python3 tools/test_seed_generics.py
	python3 tools/test_seed_nested.py
	python3 tools/test_seed_std.py
	python3 tools/test_seed_enums.py
	python3 tools/test_seed_structs.py
	python3 tools/test_seed_arrays.py
	python3 tools/test_seed_slices.py
	python3 tools/test_seed_mutable.py

.PHONY: dist bench
dist: bootstrap
	python3 tools/package.py

bench: all
	python3 bench/edits.py

.PHONY: ci ci-compiler
ci:
	$(MAKE) ci-compiler
	$(MAKE) sanitize

ci-compiler:
	python3 tools/test_stage0.py
	$(MAKE) CFLAGS="-O2 -g -Werror" test
	$(MAKE) dist
	python3 tools/test_seed_sanitize.py
	python3 tools/test_bootstrap.py
	python3 tools/test_rebuild.py
