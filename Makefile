CC ?= cc
CFLAGS ?= -O2 -g
WARN = -std=c99 -Wall -Wextra -Wpedantic
SOURCES = $(filter-out bootstrap/host.c,$(wildcard bootstrap/*.c))
HEADERS = $(wildcard bootstrap/*.h runtime/*.h)
RUNTIME = build/runtime.o build/host.o build/shared.o

.PHONY: all clean test
all: build/c100

build:
	mkdir -p $@

build/c100: $(SOURCES) $(HEADERS) $(RUNTIME) Makefile | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_INTERPRETER $(SOURCES) runtime/trap.c $(LDFLAGS) -ldl -o $@

build/runtime.o: runtime/trap.c runtime/runtime.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -fPIC -c $< -o $@

build/host.o: runtime/trap.c runtime/runtime.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_HOST -fPIC -c $< -o $@

build/shared.o: runtime/trap.c runtime/runtime.h | build
	$(CC) $(CPPFLAGS) $(CFLAGS) $(WARN) -DC100_SHARED -fPIC -c $< -o $@

test: all
	python3 tools/test.py --lint
	python3 tools/test.py --compiler build/c100
	python3 tools/test_driver.py build/c100
	python3 tools/test_syntax.py build/c100
	python3 tools/test_sema.py build/c100
	python3 tools/test_live.py build/c100
	python3 tools/test_abi.py build/c100
	python3 tools/test_service.py build/c100
	python3 tools/test_proof.py build/c100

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
