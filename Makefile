PY      ?= python3
CXX     ?= g++
# No fused multiply-add contraction: results must not depend on the CPU the code was built for.
CXXFLAGS = -std=c++20 -O3 -flto=auto -Wall -Wextra -fPIC -ffp-contract=off -fno-math-errno -Icpp/include
ifeq ($(shell uname -m),x86_64)
CXXFLAGS += -march=x86-64-v2
endif
PYINC   := $(shell $(PY) -m pybind11 --includes)
EXT     := $(shell $(PY) -c "import sysconfig;print(sysconfig.get_config_var('EXT_SUFFIX'))")
SRC      = order_book matching_engine features strategy market_tape simulator tools itch
OBJ      = $(SRC:%=build/%.o)
HDR      = $(wildcard cpp/include/quantlob/*.hpp)
LIB      = python/quantlob/_core$(EXT)

ASAN_TESTS = $(addprefix tests/test_,$(addsuffix .py,book queue pnl latency_inventory tape stream terminal)) tests/test_monitor.py::test_a_window_cut_from_the_index_is_the_same_window tests/test_monitor.py::test_notes_on_the_way_change_no_result

.PHONY: all test bench clean asan demo serve check site
all: $(LIB) build/bench

build/%.o: cpp/src/%.cpp $(HDR)
	@mkdir -p build
	$(CXX) $(CXXFLAGS) -c $< -o $@
build/bindings.o: cpp/src/bindings.cpp $(HDR)
	@mkdir -p build
	$(CXX) $(CXXFLAGS) -fvisibility=hidden $(PYINC) -c $< -o $@
$(LIB): $(OBJ) build/bindings.o
	$(CXX) $(CXXFLAGS) -shared $^ -o $@
build/bench: cpp/bench/bench.cpp $(OBJ)
	$(CXX) $(CXXFLAGS) $^ -o $@

test: all
	PYTHONPATH=python $(PY) -m pytest -q tests
demo: all
	PYTHONPATH=python $(PY) -m quantlob demo
serve: all
	PYTHONPATH=python $(PY) -m quantlob serve
check: all
	PYTHONPATH=python $(PY) -m quantlob check
site: all
	PYTHONPATH=python $(PY) scripts/build_site.py --static --out build/site
bench: build/bench
	./build/bench 1000000
# address + undefined-behaviour sanitizers: the native benchmark, then the tests on a sanitized build of the whole extension
ASANFLAGS = -std=c++20 -O1 -g -fPIC -ffp-contract=off -fsanitize=address,undefined -fno-sanitize-recover -Icpp/include
ASANOBJ   = $(SRC:%=build/asan/obj/%.o)
ASANLIB   = build/asan/quantlob/_core$(EXT)
build/asan/obj/%.o: cpp/src/%.cpp $(HDR)
	@mkdir -p build/asan/obj
	$(CXX) $(ASANFLAGS) -fvisibility=hidden $(PYINC) -c $< -o $@
build/bench_asan: cpp/bench/bench.cpp $(ASANOBJ)
	$(CXX) $(ASANFLAGS) $^ -o $@
asan: build/bench_asan $(ASANOBJ) build/asan/obj/bindings.o
	./build/bench_asan 60000
	cp -r python/quantlob build/asan/
	$(CXX) $(ASANFLAGS) -shared $(ASANOBJ) build/asan/obj/bindings.o -o $(ASANLIB)
	LD_PRELOAD="$(shell $(CXX) -print-file-name=libasan.so) $(shell $(CXX) -print-file-name=libubsan.so)" ASAN_OPTIONS=detect_leaks=0 QL_PYTHON=build/asan OMP_NUM_THREADS=1 $(PY) -m pytest -q -p no:cacheprovider $(ASAN_TESTS) -k "not golden and not licensed and not server and not stored and not rehearsal and not experiment and not leaves and not foreign and not explained and not proven and not recorded_coin"
clean:
	rm -rf build python/quantlob/_core*.so
