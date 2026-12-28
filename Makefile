CC ?= cc
CFLAGS ?= -O2 -g
WARN = -std=c99 -Wall -Wextra -Wpedantic
SOURCES = $(filter-out bootstrap/host.c,$(wildcard bootstrap/*.c))
HEADERS = $(wildcard bootstrap/*.h runtime/*.h)
RUNTIME = build/runtime.o build/host.o build/shared.o build/task.o

.PHONY: all clean test
all: build/c100

build:
	mkdir -p $@

build/c100: $(SOURCES) $(HEADERS) $(RUNTIME) Makefile | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_INTERPRETER $(SOURCES) runtime/trap.c runtime/task.c $(LDFLAGS) -ldl -o $@

build/runtime.o: runtime/trap.c runtime/runtime.h runtime/cast.h runtime/codes.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -fPIC -c $< -o $@

build/host.o: runtime/trap.c runtime/runtime.h runtime/cast.h runtime/codes.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_HOST -fPIC -c $< -o $@

build/shared.o: runtime/trap.c runtime/runtime.h runtime/cast.h runtime/codes.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_SHARED -fPIC -c $< -o $@

build/task.o: runtime/task.c runtime/task.h runtime/runtime.h runtime/codes.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -fPIC -c $< -o $@

TEST_CC ?= build/c100

test: all
	python3 tools/test.py --lint
	python3 tools/test.py --compiler $(TEST_CC)
	python3 tools/test_driver.py $(TEST_CC)
	python3 tools/test_syntax.py $(TEST_CC)
	python3 tools/test_sema.py $(TEST_CC)
	python3 tools/test_live.py $(TEST_CC)
	python3 tools/test_abi.py $(TEST_CC)
	python3 tools/test_service.py $(TEST_CC)
	python3 tools/test_proof.py $(TEST_CC)
	python3 tools/test_extension_syntax.py $(TEST_CC)
	python3 tools/test_extension_sema.py $(TEST_CC)
	python3 tools/test_extension_flow.py $(TEST_CC)
	python3 tools/test_generics.py $(TEST_CC)
	python3 tools/test_borrowed.py $(TEST_CC)
	python3 tools/test_core.py $(TEST_CC)
	python3 tools/test_async.py $(TEST_CC)
	python3 tools/test_async_sema.py $(TEST_CC)
	python3 tools/test_async_metadata.py $(TEST_CC)
	python3 tools/test_schedule.py $(TEST_CC)

.PHONY: sanitize
build/c100-sanitize: $(SOURCES) $(HEADERS) $(RUNTIME) Makefile | build
	$(CC) $(CPPFLAGS) $(WARN) -O1 -g -fno-omit-frame-pointer -fno-pie -no-pie -fsanitize=address,undefined -fno-sanitize-recover=all -DC100_INTERPRETER $(SOURCES) runtime/trap.c runtime/task.c $(LDFLAGS) -ldl -o $@

sanitize: build/c100-sanitize
	ASAN_OPTIONS=detect_leaks=1 $(MAKE) test TEST_CC=build/c100-sanitize

clean:
	$(RM) -r build

.PHONY: bootstrap
bootstrap: all
	python3 tools/bootstrap.py

.PHONY: dist bench
dist: bootstrap
	python3 tools/package.py

bench: all
	python3 bench/edits.py

.PHONY: ci
ci:
	$(MAKE) CFLAGS="-O2 -g -Werror" test
	$(MAKE) sanitize
	$(MAKE) dist
