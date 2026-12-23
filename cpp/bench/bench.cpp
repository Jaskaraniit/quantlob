// Native benchmark on a deterministic synthetic dataset (no Python in the loop).
#include <sys/resource.h>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include "quantlob/simulator.hpp"
#include "quantlob/tools.hpp"
using namespace ql;
using clk = std::chrono::steady_clock;
static double secs(clk::time_point a) { return std::chrono::duration<double>(clk::now() - a).count(); }

int main(int argc, char** argv) {
  const size_t n = argc > 1 ? std::strtoull(argv[1], nullptr, 10) : 1'000'000;
  SynthParams p; p.n = n; p.seed = 7; p.informed = 0.3;
  const auto cmds = generate_flow(p);
  auto t = clk::now();
  const auto ev = run_commands(cmds, nullptr, nullptr);
  const double tm = secs(t);
  std::printf("{\"commands\":%zu,\"events\":%zu,\"matching_cmds_per_s\":%.0f", cmds.size(), ev.size(), cmds.size() / tm);
  double best = 1e9;
  for (int r = 0; r < 5; ++r) { LimitOrderBook b; t = clk::now(); for (const Event& e : ev) b.apply(e); best = std::min(best, secs(t)); if (!b.validate().empty()) return 1; }
  std::printf(",\"book_events_per_s\":%.0f", ev.size() / best);
  SimConfig c;
  c.t_start = ev.front().ts + 10'000'000'000; c.t_end = ev.back().ts - 60'000'000'000;
  c.strat.kind = 2; c.strat.gamma = 0.05; c.strat.k = 2.5; c.strat.A = 1.0; c.risk.max_pos = 1000;
  best = 1e9; size_t orders = 0, fills = 0;
  for (int r = 0; r < 3; ++r) { t = clk::now(); Simulator s = make_simulator(ev.data(), ev.size(), c); s.run(); best = std::min(best, secs(t)); orders = s.orders.size(); fills = s.fills.size(); }
  rusage u; getrusage(RUSAGE_SELF, &u);
  // the same run from a compiled tape must give the same orders and fills
  t = clk::now(); const MarketTape tape(ev.data(), ev.size(), c.tick, c.feat, {}); const double compiled = secs(t);
  double fast = 1e9;
  for (int r = 0; r < 3; ++r) {
    t = clk::now(); TapeSimulator s = make_simulator(tape, c); s.run(); fast = std::min(fast, secs(t));
    if (s.orders.size() != orders || s.fills.size() != fills) { std::puts("\ntape and book disagree"); return 1; }
  }
  std::printf(",\"tape_events_per_s\":%.0f,\"tape_compile_s\":%.4f", ev.size() / fast, compiled);
  std::printf(",\"sim_events_per_s\":%.0f,\"sim_seconds\":%.4f,\"orders\":%zu,\"orders_per_s\":%.0f,\"fills\":%zu,\"peak_rss_mb\":%.1f}\n",
              ev.size() / best, best, orders, orders / best, fills, u.ru_maxrss / 1024.0);
}
