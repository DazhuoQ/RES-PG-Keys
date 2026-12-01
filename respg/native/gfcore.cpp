// Native core of GF (Algorithm 1): target cone, propagation, flow
// filtering, groups, flow pricing with branching, and candidate sets.
// The joint part of the selection program (Equation 4) is solved in
// Python with HiGHS (respg/gf.py).
//
// Tested against the complete integer program on random instances
// (tests/test_gf.py).
//
// Interface: plain C ABI over int arrays (ctypes). gf_run() fills an
// internal int64 output buffer that gf_out() copies out.
#include <algorithm>
#include <array>
#include <iterator>
#include <map>
#include <memory>
#include <string>
#include <chrono>
#include <climits>
#include <deque>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <queue>
#include <set>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#include <sys/mman.h>

using namespace std;
typedef long long ll;
static const ll BIG = 1000000000000LL;
static const ll INF = LLONG_MAX / 4;

struct Infeasible {};
struct Timeout {};
struct Wide {};

// ------------------------------------------------------------------ input
struct In {
  int n, A, C, R, W, K;
  const int8_t *z0, *dom;          // dom bitmask: 1 = status 0 allowed, 2 = status 1 allowed
  const int *a_key, *a_obj, *a_tup, *orow, *trow;
  const int *cond_sp, *sup_ep, *sup_e;   // conditions 0..A-1 assocs, A..A+C-1 scopes
  const int *e_cp, *e_c;                 // edge -> conditions
  const int *row_lo, *row_hi, *row_p, *row_a, *row_key, *row_isobj;
  const int *w_p, *w_e;
  const int *kM, *kS, *ko_p, *ko;        // key flags, S0 objects per key (sorted)
  const int *s_key, *s_obj, *s_req;
};

struct Opt {
  int cone, filtering, coarsening, incremental, branch_limit, antichain_limit;
  double time_limit;
  int decomposition, enum_limit, merge_limit, lazy;
  ll master_bb;
  int witness_classes;
  ll cone_budget;         // > 0: truncated cone of about this many edges (lazy pricing)
  int cone_mode;          // truncated cone: 0 drop its outside, 1 freeze it at z0
  int cone_theta;         // the whole cone instead, if it has at most cone_theta times the budget
  ll wide_bb;             // search over wide groups: budget (nodes plus prices); 0 off
  ll wide_min;            // ... used for components whose wide groups have at least this many edges
};

static vector<ll> OUT;
static const bool DBG = getenv("GF_DEBUG") != nullptr;   // diagnostic traces on stderr
static unordered_map<long long,int>* CTROW = nullptr;   // (key2, tuple2) -> tuple row of key2
static const int8_t* WMASK = nullptr;   // witnesses to enforce (null: all); the others only block alternatives

// ------------------------------------------------------------- min-cost flow
struct Net {
  int n;
  vector<int> u, v, lo, hi;
  vector<vector<int>> out, inn;
  vector<int> f0;                 // base circulation (optimal for c0)
  vector<int> finit;              // initial truths (for decoding)
  vector<ll> c0;
  vector<ll> pi0;                 // potentials certifying f0 (empty = zeros)
  ll st_dijkstra = 0, st_fallback = 0;
  // potentials with nonnegative reduced residual costs for flow f under
  // costs c (queue-based Bellman-Ford; f must be optimal)
  bool potentials(const vector<int>& f, const vector<ll>& c, vector<ll>& pi) {
    pi.assign(n, 0);
    vector<char> inq(n, 1); deque<int> q; for (int x = 0; x < n; x++) q.push_back(x);
    ll steps = 0, cap = (ll)n * (ll)(u.size() + 1) + 10;
    while (!q.empty()) {
      int x = q.front(); q.pop_front(); inq[x] = 0;
      if (++steps > cap) return false;
      for (int a : out[x]) if (f[a] < hi[a]) { int y = v[a]; if (pi[x] + c[a] < pi[y]) { pi[y] = pi[x] + c[a]; if (!inq[y]) { inq[y] = 1; q.push_back(y); } } }
      for (int a : inn[x]) if (f[a] > lo[a]) { int y = u[a]; if (pi[x] - c[a] < pi[y]) { pi[y] = pi[x] - c[a]; if (!inq[y]) { inq[y] = 1; q.push_back(y); } } }
    }
    return true;    // reduced cost c + d_u - d_v >= 0 on every residual arc
  }
  Net(int n_) : n(n_), out(n_), inn(n_) {}
  int arc(int a, int b, int l, int h) {
    int i = u.size();
    u.push_back(a); v.push_back(b); lo.push_back(l); hi.push_back(h);
    out[a].push_back(i); inn[b].push_back(i);
    return i;
  }
  // Dijkstra from src on reduced costs c + pi_x - pi_y; stops when dst is
  // settled. Arrays persist across calls and only touched nodes are reset.
  vector<ll> D_; vector<int> P_, touched_;
  void dijkstra(int src, const vector<int>& f, const vector<ll>& c, const vector<ll>& pi,
                const vector<char>& skip, int dst) {
    st_dijkstra++;
    if ((int)D_.size() != n) { D_.assign(n, INF); P_.assign(n, -1); }
    for (int x : touched_) { D_[x] = INF; P_[x] = -1; }
    touched_.clear();
    D_[src] = 0; touched_.push_back(src);
    priority_queue<pair<ll,int>, vector<pair<ll,int>>, greater<pair<ll,int>>> pq;
    pq.push({0, src});
    while (!pq.empty()) {
      auto [d, x] = pq.top(); pq.pop();
      if (d > D_[x]) continue;
      if (x == dst) break;
      for (int a : out[x]) {
        if (skip[a] || f[a] >= hi[a]) continue;
        int y = v[a]; ll nd = d + c[a] + pi[x] - pi[y];
        if (nd < D_[y]) { if (D_[y] >= INF) touched_.push_back(y); D_[y] = nd; P_[y] = 2 * a; pq.push({nd, y}); }
      }
      for (int a : inn[x]) {
        if (skip[a] || f[a] <= lo[a]) continue;
        int y = u[a]; ll nd = d - c[a] + pi[x] - pi[y];
        if (nd < D_[y]) { if (D_[y] >= INF) touched_.push_back(y); D_[y] = nd; P_[y] = 2 * a + 1; pq.push({nd, y}); }
      }
    }
  }
  // actual potential = pi[x] + G; pi_actual += min(dist, cap) where cap is
  // the distance of the settled target (or the largest finite distance)
  void update_pi(vector<ll>& pi, ll& G, ll cap) {
    if (cap < 0) { cap = 0; for (int x : touched_) if (D_[x] < INF) cap = max(cap, D_[x]); }
    for (int x : touched_) pi[x] += min(D_[x], cap) - cap;
    G += cap;
  }
  void push_path(vector<int>& f, int src, int dst) {
    int x = dst;
    while (x != src) {
      int p = P_[x], a = p >> 1;
      if (p & 1) { f[a] -= 1; x = v[a]; } else { f[a] += 1; x = u[a]; }
    }
  }
  bool violating(int a, const vector<int>& f, const vector<ll>& c, const vector<ll>& pi) {
    ll r = c[a] + pi[u[a]] - pi[v[a]];
    return (f[a] < hi[a] && r < 0) || (f[a] > lo[a] && r > 0);
  }
  bool negative_cycle(const vector<int>& f, const vector<ll>& c) {
    vector<ll> dist(n, 0);
    vector<array<ll,3>> res;
    for (size_t a = 0; a < u.size(); a++) {
      if (f[a] < hi[a]) res.push_back({u[a], v[a], c[a]});
      if (f[a] > lo[a]) res.push_back({v[a], u[a], -c[a]});
    }
    for (int it = 0; it <= n; it++) {
      bool ch = false;
      for (auto& r : res) if (dist[r[0]] + r[2] < dist[r[1]]) { dist[r[1]] = dist[r[0]] + r[2]; ch = true; }
      if (!ch) return false;
    }
    return true;
  }
  ll solve_incremental(const vector<ll>& c, vector<int>& f) {
    f = f0;
    vector<ll> pi = pi0.empty() ? vector<ll>(n, 0) : pi0; ll G = 0;
    vector<char> bad(u.size(), 0);
    vector<int> badl;
    for (size_t a = 0; a < c.size(); a++)
      if (c[a] != c0[a] && violating(a, f, c, pi)) { bad[a] = 1; badl.push_back(a); }
    bool progress = true;
    while (!badl.empty() && progress) {
      progress = false;
      vector<int> cur = badl;
      sort(cur.begin(), cur.end());
      for (int a : cur) {
        if (!bad[a]) continue;
        if (!violating(a, f, c, pi)) { bad[a] = 0; progress = true; continue; }
        ll r = c[a] + pi[u[a]] - pi[v[a]];
        if (f[a] < hi[a] && r < 0) {
          dijkstra(v[a], f, c, pi, bad, u[a]);
          ll du = D_[u[a]];
          if (du < INF && du + r < 0) { push_path(f, v[a], u[a]); f[a] += 1; progress = true; }
          update_pi(pi, G, du < INF ? du : -1);
        } else {
          dijkstra(u[a], f, c, pi, bad, v[a]);
          ll dv = D_[v[a]];
          if (dv < INF && dv - r < 0) { push_path(f, u[a], v[a]); f[a] -= 1; progress = true; }
          update_pi(pi, G, dv < INF ? dv : -1);
        }
        if (!violating(a, f, c, pi)) bad[a] = 0;
      }
      vector<int> nb;
      for (int a : badl) if (bad[a]) nb.push_back(a);
      badl.swap(nb);
    }
    if (!badl.empty() && negative_cycle(f, c)) { st_fallback++; return solve_scratch(c, f); }
    ll tot = 0;
    for (size_t a = 0; a < c.size(); a++) tot += c[a] * f[a];
    return tot;
  }
  // Min-cost circulation from a start flow that is optimal for c except
  // for bound violations (the initial truths of a group with witness
  // classes, which overfill class capacities): clip the violating arcs,
  // then route the resulting excesses by successive shortest paths with
  // potentials. Falls back to solve_scratch if the start is not optimal.
  ll solve_from(const vector<int>& fs, const vector<ll>& c, vector<int>& f) {
    f = fs;
    vector<ll> ex(n, 0);
    for (size_t a = 0; a < u.size(); a++) {
      if (f[a] > hi[a]) { ll d = f[a] - hi[a]; f[a] = hi[a]; ex[u[a]] += d; ex[v[a]] -= d; }
      else if (f[a] < lo[a]) { ll d = lo[a] - f[a]; f[a] = lo[a]; ex[u[a]] -= d; ex[v[a]] += d; }
    }
    for (size_t a = 0; a < u.size(); a++)
      if ((f[a] < hi[a] && c[a] < 0) || (f[a] > lo[a] && c[a] > 0)) return solve_scratch(c, f);
    vector<ll> pi(n, 0), dist(n);
    vector<int> prv(n);
    while (true) {
      bool any = false;
      for (int x = 0; x < n; x++) if (ex[x] > 0) { any = true; break; }
      if (!any) break;
      st_dijkstra++;
      fill(dist.begin(), dist.end(), INF); fill(prv.begin(), prv.end(), -1);
      priority_queue<pair<ll,int>, vector<pair<ll,int>>, greater<pair<ll,int>>> pq;
      for (int x = 0; x < n; x++) if (ex[x] > 0) { dist[x] = 0; pq.push({0, x}); }
      int t = -1; ll dt = 0;
      while (!pq.empty()) {
        auto [d, x] = pq.top(); pq.pop();
        if (d > dist[x]) continue;
        if (ex[x] < 0) { t = x; dt = d; break; }
        for (int a : out[x]) if (f[a] < hi[a]) { int y = v[a]; ll nd = d + c[a] + pi[x] - pi[y]; if (nd < dist[y]) { dist[y] = nd; prv[y] = 2 * a; pq.push({nd, y}); } }
        for (int a : inn[x]) if (f[a] > lo[a]) { int y = u[a]; ll nd = d - c[a] + pi[x] - pi[y]; if (nd < dist[y]) { dist[y] = nd; prv[y] = 2 * a + 1; pq.push({nd, y}); } }
      }
      if (t < 0) { f.clear(); return INF; }
      for (int x = 0; x < n; x++) pi[x] += min(dist[x], dt);
      // bottleneck along the path
      ll b = -ex[t]; int y = t;
      while (prv[y] >= 0) { int a = prv[y] >> 1; if (prv[y] & 1) { b = min(b, (ll)(f[a] - lo[a])); y = v[a]; } else { b = min(b, (ll)(hi[a] - f[a])); y = u[a]; } }
      b = min(b, ex[y]);
      int src = y; y = t;
      while (y != src) { int a = prv[y] >> 1; if (prv[y] & 1) { f[a] -= b; y = v[a]; } else { f[a] += b; y = u[a]; } }
      ex[src] -= b; ex[t] += b;
    }
    ll tot = 0;
    for (size_t a = 0; a < c.size(); a++) tot += c[a] * f[a];
    return tot;
  }
  ll solve_scratch(const vector<ll>& c, vector<int>& f) {
    // successive shortest paths after removing lower bounds and saturating negative arcs
    int S = n, T = n + 1, N = n + 2;
    struct E { int to; ll cap, w; int rev; };
    vector<vector<E>> g(N);
    vector<ll> excess(n, 0);
    auto add = [&](int x, int y, ll cap, ll w) -> pair<int,int> {
      g[x].push_back({y, cap, w, (int)g[y].size()});
      g[y].push_back({x, 0, -w, (int)g[x].size() - 1});
      return {x, (int)g[x].size() - 1};
    };
    size_t m = u.size();
    vector<int> base(m), kind(m);
    vector<pair<int,int>> ref(m, {-1, -1});
    for (size_t a = 0; a < m; a++) {
      int x = u[a], y = v[a]; ll w = c[a];
      if (w < 0) {
        excess[y] += hi[a]; excess[x] -= hi[a]; base[a] = hi[a];
        if (hi[a] - lo[a] > 0) { ref[a] = add(y, x, hi[a] - lo[a], -w); kind[a] = 2; } else kind[a] = 0;
      } else {
        excess[y] += lo[a]; excess[x] -= lo[a]; base[a] = lo[a];
        if (hi[a] - lo[a] > 0) { ref[a] = add(x, y, hi[a] - lo[a], w); kind[a] = 1; } else kind[a] = 0;
      }
    }
    ll need = 0;
    for (int x = 0; x < n; x++) {
      if (excess[x] > 0) { add(S, x, excess[x], 0); need += excess[x]; }
      else if (excess[x] < 0) add(x, T, -excess[x], 0);
    }
    vector<ll> pi(N, 0), dist(N);
    vector<pair<int,int>> prev(N);
    ll sent = 0;
    while (sent < need) {
      st_dijkstra++;
      fill(dist.begin(), dist.end(), INF);
      dist[S] = 0;
      priority_queue<pair<ll,int>, vector<pair<ll,int>>, greater<pair<ll,int>>> pq;
      pq.push({0, S});
      while (!pq.empty()) {
        auto [d, x] = pq.top(); pq.pop();
        if (d > dist[x]) continue;
        for (int i = 0; i < (int)g[x].size(); i++) {
          E& e = g[x][i];
          if (e.cap <= 0) continue;
          ll nd = d + e.w + pi[x] - pi[e.to];
          if (nd < dist[e.to]) { dist[e.to] = nd; prev[e.to] = {x, i}; pq.push({nd, e.to}); }
        }
      }
      if (dist[T] >= INF) { f.clear(); return INF; }
      for (int x = 0; x < N; x++) if (dist[x] < INF) pi[x] += dist[x];
      ll b = need - sent; int y = T;
      while (y != S) { auto [x, i] = prev[y]; b = min(b, g[x][i].cap); y = x; }
      y = T;
      while (y != S) { auto [x, i] = prev[y]; g[x][i].cap -= b; g[y][g[x][i].rev].cap += b; y = x; }
      sent += b;
    }
    f.assign(m, 0);
    ll tot = 0;
    for (size_t a = 0; a < m; a++) {
      if (kind[a] == 0) f[a] = base[a];
      else {
        E& e = g[ref[a].first][ref[a].second];
        ll moved = g[e.to][e.rev].cap;
        f[a] = kind[a] == 1 ? base[a] + moved : base[a] - moved;
      }
      tot += c[a] * f[a];
    }
    return tot;
  }
};

// ----------------------------------------------------------------- the solver
// Arrays indexed by instance ids (edges, conditions, rows) are anonymous
// mappings: the OS hands out zero pages lazily, so a run pays only for the
// pages of the target cone it touches, not for the size of the compiled
// instance (calloc may memset: macOS medium zone, glibc below its mmap
// threshold). Every such array therefore encodes its default as zero.
// Arrays indexed by instance ids (edges, conditions, rows) are scratch
// space of a run but sized by the compiled instance. Each entry carries a
// generation stamp: an entry reads as zero unless its stamp is the array's
// current generation, so a fresh array costs no clearing. The storage is
// mapped once, kept in a pool by size, and reused by later arrays of that
// size (gf_reserve fills the pool and touches its pages when an instance is
// loaded), so a run pays neither mapping, clearing, nor page faults for
// its scratch arrays, whatever the size of the compiled instance.
static unordered_map<size_t, vector<void*>> POOL;
static size_t POOL_BYTES = 0;
static const size_t POOL_CAP = (size_t)16 << 30;
static uint32_t ARR_GEN = 0;
static size_t page_round(size_t b) { const size_t pg = 4096; return (b + pg - 1) / pg * pg; }
static void* map_get(size_t bytes) {
  bytes = page_round(bytes);
  auto it = POOL.find(bytes);
  if (it != POOL.end() && !it->second.empty()) {
    void* q = it->second.back(); it->second.pop_back(); POOL_BYTES -= bytes; return q;
  }
  void* q = mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  if (q == MAP_FAILED) throw bad_alloc();
  return q;
}
static void map_put(void* q, size_t bytes) {
  bytes = page_round(bytes);
  if (POOL_BYTES + bytes <= POOL_CAP) { POOL[bytes].push_back(q); POOL_BYTES += bytes; return; }
  munmap(q, bytes);
}
template<class T> struct Arr {
  T* p = nullptr; uint32_t* s = nullptr; size_t n_ = 0; uint32_t g = 0;
  struct Ref {
    T* v; uint32_t* st; uint32_t g;
    operator T() const { return *st == g ? *v : T(0); }
    Ref& operator=(T x) { *st = g; *v = x; return *this; }
    Ref& operator=(const Ref& o) { return *this = (T)o; }
  };
  Arr() = default;
  Arr(const Arr&) = delete; Arr& operator=(const Arr&) = delete;
  ~Arr() { release(); }
  void release() {
    if (p) { map_put(p, n_ * sizeof(T)); map_put(s, n_ * sizeof(uint32_t)); }
    p = nullptr; s = nullptr; n_ = 0;
  }
  void zero(size_t n) {
    release();
    n_ = n ? n : 1;
    p = (T*)map_get(n_ * sizeof(T)); s = (uint32_t*)map_get(n_ * sizeof(uint32_t));
    g = ++ARR_GEN;
  }
  void fill(T v) { for (size_t i = 0; i < n_; i++) { s[i] = g; p[i] = v; } }
  Ref operator[](size_t i) { return {p + i, s + i, g}; }
  T operator[](size_t i) const { return s[i] == g ? p[i] : T(0); }
};
struct Arr1 {      // int8 values >= -1 stored plus one: unset entries read as -1
  Arr<int8_t> a;
  struct Ref {
    Arr<int8_t>::Ref r;
    operator int() const { return (int)(int8_t)r - 1; }
    Ref& operator=(int v) { r = (int8_t)(v + 1); return *this; }
    Ref& operator=(const Ref& o) { return *this = (int)o; }
  };
  void init(size_t n) { a.zero(n); }
  Ref operator[](size_t i) { return {a[i]}; }
  int operator[](size_t i) const { return (int)a[i] - 1; }
};

struct UF {        // elements appear on first find; par holds parent + 1 (0: absent)
  Arr<int> par; vector<int> elems;
  explicit UF(int n = 0) { par.zero(n); }
  int find(int x) {
    if (!par[x]) { par[x] = x + 1; elems.push_back(x); return x; }
    int r = x;
    while (par[r] - 1 != r) r = par[r] - 1;
    while (par[x] - 1 != r) { int nx = par[x] - 1; par[x] = r + 1; x = nx; }
    return r;
  }
  void unite(int a, int b) { int ra = find(a), rb = find(b); if (ra != rb) par[ra] = rb + 1; }
};

struct Solver;

struct Group {
  Solver* S;
  vector<int> edges, visible, conds;
  unordered_set<int> eset;
  vector<int> net_assocs, fixed_conds, price_conds, J, keyfree;
  unordered_set<int> Jset;
  // kept edges: visible edges a request may not remove (present in every
  // priced solution); set by the search over wide groups (wide_selection)
  unordered_set<int> keep;
  unordered_map<long long,int> extra_lo;          // obj-row id -> 1
  unordered_map<int, pair<int, unordered_map<int,int>>> coarse;   // key2 -> (key1, g: tup1 -> tup2)
  bool use_ilp = false;
  // per price condition: supports as (free non-J edge or -1, J edges)
  unordered_map<int, vector<pair<int, vector<int>>>> csup;
  unordered_map<int,int> arc_of;                 // assoc -> arc
  // incremental pricing: base contributions and edge -> price conditions
  unordered_map<int, vector<int>> edge_conds;
  unordered_map<int, ll> base_part;               // condition -> constant part at the base
  ll base_const = 0;
  bool base_ready = false;
  // witness classes: complete classes of pair witnesses become capacity-1
  // nodes of the network (the target enters the flow); their witnesses are
  // covered by every plan, and the base flow is no longer feasible
  unordered_map<int,int> class_of_trow;           // tuple row -> class
  vector<int> class_cap;
  unordered_set<int> auto_cov;                    // witnesses covered by construction
  bool scratch_only = false;
  bool has_classes = false;       // the unchanged assignment violates a class capacity
  bool need_rebase = false;
  void rebase();
  unordered_set<int> no_coarsen;  // keys that may not be coarsened in this group
  void detect_witness_classes(const unordered_map<int,int>& host_of_edge);
  void affected(const unordered_set<int>& T, const unordered_map<int,int>& br, vector<int>& out);
  // lazy keys: their associations are side rows checked on the flow
  vector<int> lazy_rows;                          // tuple rows with lazy associations
  unordered_map<int, vector<int>> row_lazy;       // tuple row -> lazy associations
  unordered_map<int, vector<int>> lazy_hosts;     // lazy association -> host associations (arcs)
  Net* net = nullptr;
  ~Group() { delete net; }
  void build();
  void detect_coarsening(unordered_set<int>& coarse_assocs, const vector<int>& unknown);
  pair<ll,ll> edge_costs(int e, const unordered_set<int>& T);
  bool orphan_costs(const unordered_set<int>& T, const unordered_map<int,int>& br, ll& cnst,
                    unordered_map<int,int>* z);
  void cond_prices(int c, const unordered_set<int>& T, const unordered_map<int,int>& br,
                   ll& d0, ll& d1, vector<pair<int,int>>* s0, vector<pair<int,int>>* s1);
  bool costs(const unordered_set<int>& T, const unordered_map<int,int>& br, vector<ll>& c, ll& cnst);
  void decode(const unordered_set<int>& T, const unordered_map<int,int>& br, const vector<int>& flow,
              unordered_map<int,int>& z);
  ll price(const unordered_set<int>& T, unordered_map<int,int>& zbest);
  vector<int> coverage(const unordered_map<int,int>& z);
};

struct Plan { ll cost; vector<int> cov; unordered_map<int,int> z; };

struct Solver {
  const In& I; Opt o;
  chrono::steady_clock::time_point deadline;
  Arr<char> inE, inA, inS;
  vector<int> cone_e, cone_a, cone_s;     // cone edges, assocs, scopes (sorted)
  Arr1 fixedv;                        // -1 free
  Arr1 req;                           // per condition, -1 unknown
  Arr<int> cs_ver; Arr<int8_t> cs_val; int ver = 1;
  Arr<int> rslot;                     // row of a cone assoc -> 1 + its index in rows_list (0: other)
  vector<int> rows_list;
  Arr<int> rr_lo, rr_hi; vector<vector<int>> rr_pool; vector<int> no_open;
  bool rr_ready = false;
  // open associations of a row (residual_rows); empty for rows outside the cone
  vector<int>& ropen(int rw) { int k = rslot[rw]; return k && rr_ready ? rr_pool[k - 1] : no_open; }
  // Rows of the cone are complete (all their associations are in the cone).
  // A truncated cone (lazy pricing) also has associations whose rows were
  // not reached; such a row is dropped: no bounds (a relaxation).
  bool rin(int rw) const { return rslot[rw] != 0; }
  int lo_of(int rw) { return rin(rw) ? rr_lo[rw] : 0; }
  int hi_of(int rw) { return rin(rw) ? rr_hi[rw] : (1 << 29); }
  bool truncated = false;
  vector<int> frozen;                 // restricted truncated cone: border edges kept at z0
  Arr<char> inq_, rdirty_;            // propagate scratch, all zero between calls
  unordered_map<int, vector<vector<int>>> cond_free;
  vector<int> open_conds;
  vector<vector<int>> R; vector<int> wid;
  unordered_map<int, vector<int>> Iinc;
  unordered_map<int,int> class_edge_key;   // edge in a merged witness class -> its key
  vector<vector<int>> groups, group_conds;
  unordered_map<string, ll> st;
  vector<int> keyset_flag;            // scratch
  Solver(const In& in, Opt op) : I(in), o(op) {
    deadline = chrono::steady_clock::now() + chrono::microseconds((ll)(op.time_limit * 1e6));
  }
  void tick() { if (chrono::steady_clock::now() > deadline) throw Timeout(); }
  bool is_assoc(int c) const { return c < I.A; }

  // ------------------------------------------------------------ cone
  // Witnesses that can be present in some solution of the cone: those
  // present now, and those whose absent edges all lie in the cone and can
  // be relabeled. Every other witness keeps an absent edge outside the
  // cone, which no solution changes, so it never needs to be broken
  // (Lemma "Cone").
  vector<int> act_w;
  void compute_cone() {
    inE.zero(I.n); inA.zero(I.A); inS.zero(I.C); rslot.zero(I.R);
    vector<int> stack, astack;
    // witnesses waiting for absent edges: edge -> witnesses, count per witness
    unordered_map<int, vector<int>> waiting;
    vector<int> need(I.W, 0);
    vector<char> wseen(I.W, 0);
    // Fixed edges are recorded (their statuses are read by the cone's
    // conditions) but not expanded: they never change, so they cannot
    // propagate an edit to the other conditions they occur in.
    function<void(int)> add_witness;
    // truncated cone: a FIFO of associations (~a) whose tuple rows are
    // expanded breadth-first from all seeds at once. An edge's own
    // conditions enter with the edge, and an association's object row with
    // the association (eager), so every object in the cone is complete
    // (its edges, conditions, and object rows) and only tuple rows, which
    // reach other objects, can be cut off. Scope conditions are then
    // absorbed and keys coarsened as in the whole cone.
    const bool fifo = o.cone_budget > 0;
    vector<int> fq, eager, eager_rows;
    auto add_edge = [&](int e) {
      if (inE[e]) return;
      inE[e] = 1; cone_e.push_back(e);
      if (I.dom[e] != 3) return;
      if (fifo) eager.push_back(e); else stack.push_back(e);
      if (!I.z0[e]) {
        auto it = waiting.find(e);
        if (it != waiting.end()) { for (int w : it->second) if (--need[w] == 0) add_witness(w); waiting.erase(it); }
      }
    };
    add_witness = [&](int w) {
      if (wseen[w] || (WMASK && !WMASK[w])) return;
      wseen[w] = 1; act_w.push_back(w);
      for (int j = I.w_p[w]; j < I.w_p[w + 1]; j++) add_edge(I.w_e[j]);
    };
    vector<int> seeds;
    for (int w = 0; w < I.W; w++) {
      vector<int> es;
      bool never = false;
      for (int j = I.w_p[w]; j < I.w_p[w + 1]; j++) {
        int e = I.w_e[j];
        if (I.z0[e]) continue;
        if (!(I.dom[e] & 2)) { never = true; break; }   // stays absent: never present
        if (I.dom[e] == 3) es.push_back(e);
      }
      if (never) continue;
      sort(es.begin(), es.end()); es.erase(unique(es.begin(), es.end()), es.end());
      need[w] = es.size();
      for (int e : es) waiting[e].push_back(w);
      if (es.empty()) seeds.push_back(w);
    }
    for (int w : seeds) add_witness(w);
    auto add_sup = [&](int c) {
      for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1]; s++)
        for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) add_edge(I.sup_e[j]);
    };
    auto add_assoc = [&](int a) {
      if (inA[a]) return;
      inA[a] = 1; cone_a.push_back(a);
      if (fifo) { fq.push_back(~a); eager_rows.push_back(I.orow[a]); } else astack.push_back(a);
      add_sup(a);
    };
    auto add_scope = [&](int s) { if (!inS[s]) { inS[s] = 1; cone_s.push_back(s); add_sup(I.A + s); } };
    if (fifo) {
      // Stops when the cone has cone_budget edges. Edges left in the queue
      // keep their other conditions out of the cone, associations left in it
      // their rows (unless reached otherwise): both are dropped constraints.
      // A row is expanded at once with all its associations, so every row
      // in rows_list is complete.
      // The budget counts from the witnesses' edges. The traversal goes on
      // up to cone_theta times the budget: if the cone is complete by then,
      // it is taken whole; otherwise it is cut back to the budget.
      size_t head = 0;
      auto drain = [&]() {
        while (!eager.empty() || !eager_rows.empty()) {
          while (!eager.empty()) {
            int x = eager.back(); eager.pop_back();
            for (int j = I.e_cp[x]; j < I.e_cp[x + 1]; j++) {
              int c = I.e_c[j];
              if (c < I.A) add_assoc(c); else add_scope(c - I.A);
            }
          }
          while (!eager_rows.empty() && eager.empty()) {
            int r = eager_rows.back(); eager_rows.pop_back();
            if (rslot[r]) continue;
            rows_list.push_back(r); rslot[r] = rows_list.size();
            for (int j = I.row_p[r]; j < I.row_p[r + 1]; j++) add_assoc(I.row_a[j]);
          }
        }
      };
      drain();
      ll budget = max(o.cone_budget, (ll)cone_e.size()), cap = budget * max(o.cone_theta, 1);
      st["cone_budget"] = budget;
      array<size_t, 7> snap{}; bool snapped = false;
      while (true) {
        drain();
        if (!snapped && (ll)cone_e.size() >= budget) {
          snap = {cone_e.size(), cone_a.size(), cone_s.size(), rows_list.size(), act_w.size(), head, fq.size()};
          snapped = true;
        }
        if ((ll)cone_e.size() >= cap) { truncated = true; break; }
        if (head >= fq.size()) break;
        int x = fq[head++];
        {
          int a = ~x;
          for (int r : {I.orow[a], I.trow[a]}) {
            if (rslot[r]) continue;
            rows_list.push_back(r); rslot[r] = rows_list.size();
            for (int j = I.row_p[r]; j < I.row_p[r + 1]; j++) add_assoc(I.row_a[j]);
          }
        }
      }
      if (truncated) {        // back to the budget
        for (size_t k = snap[0]; k < cone_e.size(); k++) inE[cone_e[k]] = 0;
        for (size_t k = snap[1]; k < cone_a.size(); k++) inA[cone_a[k]] = 0;
        for (size_t k = snap[2]; k < cone_s.size(); k++) inS[cone_s[k]] = 0;
        for (size_t k = snap[3]; k < rows_list.size(); k++) rslot[rows_list[k]] = 0;
        cone_e.resize(snap[0]); cone_a.resize(snap[1]); cone_s.resize(snap[2]); rows_list.resize(snap[3]);
        act_w.resize(snap[4]); head = snap[5]; fq.resize(snap[6]);
      }
      // Restriction instead of relaxation: everything outside the cone keeps
      // its status. The rows of border associations stay constraints, with
      // their associations outside the cone at their initial truths (as
      // fixed associations), and border edges with a condition outside the
      // cone keep their status, so that those conditions do not change.
      if (truncated && o.cone_mode == 1) {
        for (size_t k = head; k < fq.size(); k++) {
          int x = fq[k];
          if (x < 0) {
            for (int r : {I.orow[~x], I.trow[~x]}) if (!rslot[r]) { rows_list.push_back(r); rslot[r] = rows_list.size(); st["restricted_rows"]++; }
          } else {
            for (int j = I.e_cp[x]; j < I.e_cp[x + 1]; j++) {
              int c = I.e_c[j];
              if (!(c < I.A ? inA[c] : inS[c - I.A])) { frozen.push_back(x); break; }
            }
          }
        }
        st["frozen_edges"] = frozen.size();
      }
    }
    while (!stack.empty() || !astack.empty()) {
      while (!stack.empty()) {
        int e = stack.back(); stack.pop_back();
        for (int j = I.e_cp[e]; j < I.e_cp[e + 1]; j++) {
          int c = I.e_c[j];
          if (c < I.A) add_assoc(c);
          else if (!inS[c - I.A]) { inS[c - I.A] = 1; cone_s.push_back(c - I.A); add_sup(c); }
        }
      }
      while (!astack.empty()) {
        int a = astack.back(); astack.pop_back();
        for (int r : {I.orow[a], I.trow[a]}) {
          if (rslot[r]) continue;
          rows_list.push_back(r); rslot[r] = rows_list.size();
          for (int j = I.row_p[r]; j < I.row_p[r + 1]; j++) add_assoc(I.row_a[j]);
        }
      }
    }
    // ascending order, as the scans over the whole instance they replace
    sort(cone_e.begin(), cone_e.end()); sort(cone_a.begin(), cone_a.end()); sort(cone_s.begin(), cone_s.end());
    sort(act_w.begin(), act_w.end());
    st["active_witnesses"] = act_w.size();
  }
  void all_in() {
    inE.zero(I.n); inA.zero(I.A); inS.zero(I.C); rslot.zero(I.R);
    act_w.clear(); for (int w = 0; w < I.W; w++) if (!WMASK || WMASK[w]) act_w.push_back(w);
    inE.fill(1); inA.fill(1); inS.fill(1);
    cone_e.resize(I.n); for (int e = 0; e < I.n; e++) cone_e[e] = e;
    cone_a.resize(I.A); for (int a = 0; a < I.A; a++) cone_a[a] = a;
    cone_s.resize(I.C); for (int s = 0; s < I.C; s++) cone_s[s] = s;
    rows_list.resize(I.R); for (int r = 0; r < I.R; r++) { rows_list[r] = r; rslot[r] = r + 1; }
  }

  // ------------------------------------------------------------ conditions
  int cond_state(int c) {
    if (cs_ver[c] == ver) return cs_val[c];
    bool live = false; int res = -2;
    for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1] && res == -2; s++) {
      bool dead = false, fr = false;
      for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) {
        int v = fixedv[I.sup_e[j]];
        if (v == 0) { dead = true; break; }
        if (v < 0) fr = true;
      }
      if (dead) continue;
      if (!fr) res = 1; else live = true;
    }
    if (res == -2) res = live ? -1 : 0;
    cs_ver[c] = ver; cs_val[c] = res;
    return res;
  }
  int truth(int c) {
    int v = cond_state(c);
    if (v >= 0) { if (req[c] >= 0 && req[c] != v) throw Infeasible(); return v; }
    return req[c];
  }
  int init_truth(int a) {
    for (int s = I.cond_sp[a]; s < I.cond_sp[a + 1]; s++) {
      bool all = true;
      for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) if (!I.z0[I.sup_e[j]]) { all = false; break; }
      if (all) return 1;
    }
    return 0;
  }
  int atruth(int a) { return inA[a] ? truth(a) : init_truth(a); }
  bool cond_in(int c) { return c < I.A ? inA[c] : inS[c - I.A]; }

  void propagate(vector<int> queue) {
    // both scratch arrays are zero again when the queues drain
    auto& inq = inq_; auto& rdirty = rdirty_;
    for (int c : queue) inq[c] = 1;
    vector<int> rlist;
    auto fix = [&](int e, int v) {
      int old = fixedv[e];
      if (old >= 0) { if (old != v) throw Infeasible(); return; }
      if (!(I.dom[e] & (v ? 2 : 1))) throw Infeasible();
      fixedv[e] = v; ver++;
      for (int j = I.e_cp[e]; j < I.e_cp[e + 1]; j++) {
        int c = I.e_c[j];
        if (cond_in(c) && !inq[c]) { inq[c] = 1; queue.push_back(c); }
      }
    };
    while (!queue.empty() || !rlist.empty()) {
      tick();
      while (!queue.empty()) {
        int c = queue.back(); queue.pop_back(); inq[c] = 0;
        int d = cond_state(c), r = req[c];
        if (d >= 0 && r >= 0 && d != r) throw Infeasible();
        if (c < I.A) for (int rw : {I.orow[c], I.trow[c]}) if (!rdirty[rw] && rin(rw)) { rdirty[rw] = 1; rlist.push_back(rw); }
        if (d >= 0 || r < 0) continue;
        vector<vector<int>> live;
        for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1]; s++) {
          bool dead = false; vector<int> fr;
          for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) {
            int e = I.sup_e[j]; if (fixedv[e] == 0) { dead = true; break; }
            if (fixedv[e] < 0) fr.push_back(e);
          }
          if (!dead) live.push_back(fr);
        }
        if (r == 1) {
          if (live.empty()) throw Infeasible();
          if (live.size() == 1) for (int e : live[0]) fix(e, 1);
        } else {
          for (auto& fr : live) { if (fr.size() == 1) fix(fr[0], 0); else if (fr.empty()) throw Infeasible(); }
        }
      }
      if (!rlist.empty()) {
        int rw = rlist.back(); rlist.pop_back(); rdirty[rw] = 0;
        int lo = I.row_lo[rw], hi = I.row_hi[rw], t = 0;
        vector<int> opn;
        for (int j = I.row_p[rw]; j < I.row_p[rw + 1]; j++) {
          int a = I.row_a[j], v = atruth(a);
          if (v < 0) opn.push_back(a); else if (v == 1) t++;
        }
        if (t > hi || t + (int)opn.size() < lo) throw Infeasible();
        int setv = -1;
        if (!opn.empty() && t == hi) setv = 0;
        else if (!opn.empty() && t + (int)opn.size() == lo) setv = 1;
        if (setv >= 0) for (int a : opn) { req[a] = setv; if (!inq[a]) { inq[a] = 1; queue.push_back(a); } }
      }
    }
  }

  void residual_rows() {
    if (!rr_ready) { rr_lo.zero(I.R); rr_hi.zero(I.R); rr_pool.assign(rows_list.size(), {}); rr_ready = true; }
    for (int rw : rows_list) {
      auto& op = ropen(rw);
      op.clear();
      int t = 0;
      for (int j = I.row_p[rw]; j < I.row_p[rw + 1]; j++) {
        int a = I.row_a[j], v = atruth(a);
        if (v < 0) op.push_back(a); else if (v == 1) t++;
      }
      rr_lo[rw] = max(0, I.row_lo[rw] - t); rr_hi[rw] = I.row_hi[rw] - t;
    }
  }

  static vector<int> scc(int n, const vector<vector<int>>& adj) {
    vector<int> idx(n, -1), low(n, 0), comp(n, -1), st; vector<char> onst(n, 0);
    int counter = 0, c = 0;
    for (int s = 0; s < n; s++) {
      if (idx[s] >= 0) continue;
      vector<pair<int,int>> work{{s, 0}};
      idx[s] = low[s] = counter++; st.push_back(s); onst[s] = 1;
      while (!work.empty()) {
        auto& [v, pi] = work.back();
        if (pi < (int)adj[v].size()) {
          int w = adj[v][pi++];
          if (idx[w] < 0) { idx[w] = low[w] = counter++; st.push_back(w); onst[w] = 1; work.push_back({w, 0}); }
          else if (onst[w]) low[v] = min(low[v], idx[w]);
        } else {
          int vv = v; work.pop_back();
          if (!work.empty()) { int uu = work.back().first; low[uu] = min(low[uu], low[vv]); }
          if (low[vv] == idx[vv]) { while (true) { int w = st.back(); st.pop_back(); onst[w] = 0; comp[w] = c; if (w == vv) break; } c++; }
        }
      }
    }
    return comp;
  }

  Arr<int> nid_;        // row -> node id (>= 2) in the current key network (0 unused)
  bool nid_ready = false;
  vector<int> flow_filter() {
    residual_rows();
    unordered_map<int, vector<int>> by_key;
    for (int rw : rows_list) if (I.row_isobj[rw] && !ropen(rw).empty()) by_key[I.row_key[rw]].push_back(rw);
    vector<int> newly;
    if (!nid_ready) { nid_.zero(I.R); nid_ready = true; }
    for (auto& [k, orows] : by_key) {
      tick();
      vector<int> used;
      int nn = 2;
      auto node = [&](int rw) { if (!nid_[rw]) { nid_[rw] = nn++; used.push_back(rw); } return nid_[rw]; };
      struct Arc { int u, v, lo, hi, f, a; };
      vector<Arc> arcs;
      vector<int> tuples;
      vector<int> tflow;     // by node id
      for (int rw : orows) {
        int on = node(rw), of = 0;
        for (int a : ropen(rw)) {
          int tr = I.trow[a]; bool fresh = !nid_[tr]; int tn = node(tr); int f = init_truth(a);
          if (fresh) tuples.push_back(tr);
          if ((int)tflow.size() <= tn) tflow.resize(tn + 1, 0);
          arcs.push_back({on, tn, 0, 1, f, a}); of += f; tflow[tn] += f;
        }
        arcs.push_back({0, on, rr_lo[rw], rr_hi[rw], of, -1});
      }
      int total = 0;
      for (int tr : tuples) { int tn = nid_[tr]; arcs.push_back({tn, 1, 0, hi_of(tr), tflow[tn], -1}); total += tflow[tn]; }
      arcs.push_back({1, 0, 0, 1000000000, total, -1});
      int n = nn;
      vector<int> deg(n + 1, 0);
      for (auto& x : arcs) { if (x.f < x.hi) deg[x.u + 1]++; if (x.f > x.lo) deg[x.v + 1]++; }
      for (int x = 0; x < n; x++) deg[x + 1] += deg[x];
      vector<int> adj(deg[n]), pos(deg.begin(), deg.end() - 1);
      for (auto& x : arcs) { if (x.f < x.hi) adj[pos[x.u]++] = x.v; if (x.f > x.lo) adj[pos[x.v]++] = x.u; }
      auto comp = scc_csr(n, deg, adj);
      for (auto& x : arcs) if (x.a >= 0 && comp[x.u] != comp[x.v] && req[x.a] < 0) { req[x.a] = x.f; newly.push_back(x.a); }
      for (int rw : used) nid_[rw] = 0;
    }
    return newly;
  }

  static vector<int> scc_csr(int n, const vector<int>& off, const vector<int>& adj) {
    vector<int> idx(n, -1), low(n, 0), comp(n, -1), st; vector<char> onst(n, 0);
    int counter = 0, c = 0;
    vector<pair<int,int>> work;
    for (int s = 0; s < n; s++) {
      if (idx[s] >= 0) continue;
      work.assign(1, {s, off[s]});
      idx[s] = low[s] = counter++; st.push_back(s); onst[s] = 1;
      while (!work.empty()) {
        auto& [v, pi] = work.back();
        if (pi < off[v + 1]) {
          int w = adj[pi++];
          if (idx[w] < 0) { idx[w] = low[w] = counter++; st.push_back(w); onst[w] = 1; work.push_back({w, off[w]}); }
          else if (onst[w]) low[v] = min(low[v], idx[w]);
        } else {
          int vv = v; work.pop_back();
          if (!work.empty()) { int uu = work.back().first; low[uu] = min(low[uu], low[vv]); }
          if (low[vv] == idx[vv]) { while (true) { int w = st.back(); st.pop_back(); onst[w] = 0; comp[w] = c; if (w == vv) break; } c++; }
        }
      }
    }
    return comp;
  }

  vector<vector<int>> live_free(int c) {
    vector<vector<int>> res;
    for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1]; s++) {
      bool dead = false; vector<int> fr;
      for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) {
        int e = I.sup_e[j]; if (fixedv[e] == 0) { dead = true; break; }
        if (fixedv[e] < 0) fr.push_back(e);
      }
      if (!dead) res.push_back(fr);
    }
    return res;
  }

  void build_groups() {
    UF uf(I.n);
    open_conds.clear();
    for (int a : cone_a) if (cond_state(a) < 0) open_conds.push_back(a);
    for (int s : cone_s) if (cond_state(I.A + s) < 0) open_conds.push_back(I.A + s);
    for (int c : open_conds) {
      auto lf = live_free(c);
      int first = -1;
      for (auto& s : lf) for (int e : s) { uf.find(e); if (first < 0) first = e; else uf.unite(first, e); }
      cond_free[c] = move(lf);
    }
    residual_rows();
    for (int rw : rows_list) {
      if (ropen(rw).empty()) continue;
      bool constrains = rr_lo[rw] > 0 || rr_hi[rw] < (int)ropen(rw).size();
      if (!constrains) continue;
      int first = -1;
      for (int a : ropen(rw)) {
        auto it = cond_free.find(a);
        if (it == cond_free.end()) continue;
        for (auto& s : it->second) for (int e : s) { if (first < 0) first = e; else uf.unite(first, e); }
      }
    }
    if (o.witness_classes) merge_witness_classes(uf);
    for (int w : act_w) {
      bool dead = false; vector<int> r;
      for (int j = I.w_p[w]; j < I.w_p[w + 1]; j++) { int e = I.w_e[j]; if (fixedv[e] == 0) { dead = true; break; } if (fixedv[e] < 0) r.push_back(e); }
      if (dead) continue;
      sort(r.begin(), r.end()); r.erase(unique(r.begin(), r.end()), r.end());
      if (r.empty()) throw Infeasible();
      int j = R.size();
      for (int e : r) { Iinc[e].push_back(j); uf.find(e); }
      R.push_back(r); wid.push_back(w);
    }
    unordered_map<int,int> gix;
    vector<int> elems = uf.elems;
    for (int e : elems) {
      int r = uf.find(e);
      auto it = gix.find(r);
      if (it == gix.end()) { gix[r] = groups.size(); groups.push_back({e}); group_conds.push_back({}); }
      else groups[it->second].push_back(e);
    }
    for (auto& g : groups) sort(g.begin(), g.end());
    for (int c : open_conds) {
      auto& lf = cond_free[c];
      for (auto& s : lf) if (!s.empty()) { group_conds[gix[uf.find(s[0])]].push_back(c); goto next; }
      next:;
    }
    st["groups"] = groups.size();
  }

  // Groups linked by a complete class of pair witnesses are merged, so
  // that the class becomes internal to one group (see Group::
  // detect_witness_classes). Merging groups never loses exactness.
  void merge_witness_classes(UF& uf) {
    // edge -> the open association of a singleton key whose only support it is
    unordered_map<int,int> host;
    for (int c : open_conds) {
      if (c >= I.A || !I.kS[I.a_key[c]]) continue;
      auto& fr = cond_free[c];
      if (fr.size() == 1 && fr[0].size() == 1) { int e = fr[0][0]; auto it = host.find(e); if (it == host.end()) host[e] = c; else it->second = -1; }
    }
    unordered_map<int,int> par;
    function<int(int)> fd = [&](int x) { auto it = par.find(x); if (it == par.end()) { par[x] = x; return x; } while (par[x] != x) { par[x] = par[par[x]]; x = par[x]; } return x; };
    set<pair<int,int>> pairs;
    unordered_map<int, vector<int>> wit_on;         // edge -> live witnesses on it
    vector<int> wkind(I.W, 0);                      // 1: cross-tuple class pair, 2: same-tuple pair, 0: other
    vector<pair<int,int>> wtrows(I.W, {-1, -1});
    for (int w : act_w) {
      vector<int> r;
      bool dead = false;
      for (int j = I.w_p[w]; j < I.w_p[w + 1]; j++) { int e = I.w_e[j]; if (fixedv[e] == 0) { dead = true; break; } if (fixedv[e] < 0) r.push_back(e); }
      sort(r.begin(), r.end()); r.erase(unique(r.begin(), r.end()), r.end());
      if (dead) continue;
      for (int e : r) wit_on[e].push_back(w);
      if (r.size() != 2) continue;
      auto h0 = host.find(r[0]), h1 = host.find(r[1]);
      if (h0 == host.end() || h1 == host.end() || h0->second < 0 || h1->second < 0) continue;
      int a = h0->second, b = h1->second;
      if (I.a_key[a] != I.a_key[b]) continue;
      if (I.trow[a] == I.trow[b]) { wkind[w] = 2; continue; }
      wkind[w] = 1; wtrows[w] = {I.trow[a], I.trow[b]};
      pairs.insert({min(a, b), max(a, b)});
      int ta = fd(I.trow[a]), tb = fd(I.trow[b]); if (ta != tb) par[ta] = tb;
    }
    if (pairs.empty()) return;
    unordered_map<int, vector<int>> trows_of;
    vector<int> keys; for (auto& kv : par) keys.push_back(kv.first);
    for (int t : keys) trows_of[fd(t)].push_back(t);
    for (auto& [root, trs] : trows_of) {
      set<int> tset(trs.begin(), trs.end());
      ll tot = 0, sq = 0; bool ok = true; int key = -1;
      vector<int> edges;
      for (int t : trs) {
        ll n = 0;
        if (!rin(t)) { ok = false; break; }
        for (int a : ropen(t)) {
          auto it = cond_free.find(a);
          if (it == cond_free.end() || it->second.size() != 1 || it->second[0].size() != 1) { ok = false; break; }
          int e = it->second[0][0];
          auto h = host.find(e);
          if (h == host.end() || h->second != a) { ok = false; break; }
          if (key < 0) key = I.a_key[a]; else if (I.a_key[a] != key) { ok = false; break; }
          edges.push_back(e); n++;
        }
        if (!ok) break;
        tot += n; sq += n * n;
      }
      if (!ok) continue;
      ll expect = (tot * tot - sq) / 2, found = 0;
      for (auto& [a, b] : pairs) if (tset.count(I.trow[a]) && tset.count(I.trow[b])) found++;
      if (found != expect || edges.size() < 2) continue;
      // merge only if the class absorbs every witness on its edges
      bool absorbs = true;
      for (int e : edges) {
        auto it = wit_on.find(e);
        if (it == wit_on.end()) continue;
        for (int w : it->second) {
          if (wkind[w] == 2) continue;
          if (wkind[w] == 1 && tset.count(wtrows[w].first) && tset.count(wtrows[w].second)) continue;
          absorbs = false; break;
        }
        if (!absorbs) break;
      }
      if (!absorbs) { st["classes_not_absorbing"]++; continue; }
      for (size_t i = 1; i < edges.size(); i++) uf.unite(edges[0], edges[i]);
      for (int e : edges) class_edge_key[e] = key;
      st["merged_classes"]++;
    }
  }

  // ------------------------------------------------------------ main
  chrono::steady_clock::time_point tlast;
  void lap(const char* name) {
    auto now = chrono::steady_clock::now();
    st[string("us_") + name] += chrono::duration_cast<chrono::microseconds>(now - tlast).count();
    tlast = now;
  }
  void run() {
    tlast = chrono::steady_clock::now();
    // fixedv, req and the condition cache are read on cone edges and cone
    // conditions only (supports of cone conditions lie in the cone)
    fixedv.init(I.n); req.init(I.A + I.C);
    cs_ver.zero(I.A + I.C); cs_val.zero(I.A + I.C);
    inq_.zero(I.A + I.C); rdirty_.zero(I.R);
    if (o.cone) compute_cone(); else all_in();
    lap("cone");
    if (truncated) st["cone_truncated"] = 1;
    st["cone_edges"] = cone_e.size();
    for (int e : cone_e) if (I.dom[e] == 1 || I.dom[e] == 2) fixedv[e] = I.dom[e] == 2 ? 1 : 0;
    for (int e : frozen) fixedv[e] = I.z0[e];
    for (int s : cone_s) req[I.A + s] = I.s_req[s];
    vector<int> q(cone_a);
    for (int s : cone_s) q.push_back(I.A + s);
    propagate(q);
    lap("propagate");
    if (o.filtering) {
      while (true) { auto nw = flow_filter(); st["filter_fixed"] += nw.size(); if (nw.empty()) break; propagate(nw); }
    }
    lap("filter");
    build_groups();
    lap("groups");
    // menus
    vector<int> fixed_list;
    for (int e : cone_e) if (fixedv[e] >= 0) fixed_list.push_back(e);
    vector<vector<Plan>> menus; vector<vector<int>> phys;
    vector<unique_ptr<Group>> wideG;          // per phys group: kept for the search if wide (not use_ilp)
    const bool search = o.decomposition && o.wide_bb > 0;
    for (size_t gi = 0; gi < groups.size(); gi++) {
      vector<int> vis;
      for (int e : groups[gi]) if (Iinc.count(e)) vis.push_back(e);
      if (vis.empty()) continue;
      tick();
      auto Gp = make_unique<Group>(); Group& G = *Gp;
      G.S = this; G.edges = groups[gi]; G.visible = vis; G.conds = group_conds[gi];
      for (int e : G.edges) G.eset.insert(e);
      G.build();
      try {
        if (G.use_ilp) throw Wide();
        menus.push_back(menu(G));
      } catch (Wide&) {
        phys.push_back(G.edges); st["phys_groups"]++;
        wideG.push_back(search && !G.use_ilp ? move(Gp) : nullptr);
      }
    }
    lap("menus");
    if (search && !phys.empty()) wide_selection(menus, phys, wideG);
    wideG.clear();
    lap("wide");
    // ---- serialize
    OUT.clear();
    OUT.push_back(0);
    OUT.push_back(fixed_list.size());
    for (int e : fixed_list) { OUT.push_back(e); OUT.push_back(fixedv[e]); }
    OUT.push_back(R.size());
    for (size_t j = 0; j < R.size(); j++) { OUT.push_back(wid[j]); OUT.push_back(R[j].size()); for (int e : R[j]) OUT.push_back(e); }
    OUT.push_back(menus.size());
    for (auto& m : menus) {
      OUT.push_back(m.size());
      for (auto& p : m) {
        OUT.push_back(p.cost); OUT.push_back(p.cov.size()); for (int w : p.cov) OUT.push_back(w);
        vector<pair<int,int>> ch;
        for (auto& [e, v] : p.z) if (v != I.z0[e]) ch.push_back({e, v});
        sort(ch.begin(), ch.end());
        OUT.push_back(ch.size()); for (auto& [e, v] : ch) { OUT.push_back(e); OUT.push_back(v); }
      }
    }
    OUT.push_back(phys.size());
    for (auto& g : phys) { OUT.push_back(g.size()); for (int e : g) OUT.push_back(e); }
    lap("serialize");
    selection(menus, phys);
    lap("selection");
  }

  vector<Plan> menu(Group& G);
  void selection(vector<vector<Plan>>& menus, vector<vector<int>>& phys);
  void wide_selection(vector<vector<Plan>>& menus, vector<vector<int>>& phys, vector<unique_ptr<Group>>& wideG);
};

// ------------------------------------------------------------------ groups
void Group::build() {
  Solver& s = *S; const In& I = s.I;
  auto T0c = chrono::steady_clock::now();
  auto blap = [&](const char* nm) { auto now = chrono::steady_clock::now(); s.st[string("gb_") + nm] += chrono::duration_cast<chrono::microseconds>(now - T0c).count(); T0c = now; };
  auto& free = s.cond_free;
  vector<int> unknown;
  for (int c : conds) if (c < I.A && s.req[c] < 0) unknown.push_back(c);
  auto binding = [&](int rw) { return s.rr_lo[rw] > 0 || s.rr_hi[rw] < (int)s.ropen(rw).size(); };
  unordered_set<int> coarse_assocs;
  blap("start");
  // a key that carries a witness class keeps its tuple rows for the class
  // capacities and is not coarsened (the coarser key then goes lazy)
  for (int e : edges) { auto it = s.class_edge_key.find(e); if (it != s.class_edge_key.end()) no_coarsen.insert(it->second); }
  if (s.o.coarsening) detect_coarsening(coarse_assocs, unknown);
  blap("coarsen");
  for (int a : unknown) {
    if (coarse_assocs.count(a)) continue;
    if (binding(I.orow[a]) || binding(I.trow[a])) net_assocs.push_back(a);
    else s.st["free_assocs"]++;
  }
  for (int c : conds) if (!(c < I.A && s.req[c] < 0)) fixed_conds.push_back(c);
  blap("netassocs");
  // absorb scope conditions (lower bound one on an object arc)
  unordered_map<int, vector<int>> by_orow;
  for (int a : net_assocs) by_orow[I.orow[a]].push_back(a);
  unordered_map<int, vector<int>> orows_of_obj;
  for (auto& [rw, ids] : by_orow) orows_of_obj[I.a_obj[ids[0]]].push_back(rw);
  // prefer object rows of singleton keys (the hosts of shared edges)
  for (auto& [o, rws] : orows_of_obj)
    stable_sort(rws.begin(), rws.end(), [&](int x, int y) {
      return I.kS[I.a_key[by_orow[x][0]]] > I.kS[I.a_key[by_orow[y][0]]]; });
  unordered_set<int> absorbed;
  for (int c : fixed_conds) {
    if (c < I.A || s.req[c] != 1) continue;
    auto& sf = free[c];
    bool single = true; set<int> sups;
    for (auto& x : sf) { if (x.size() != 1) single = false; else sups.insert(x[0]); }
    if (!single) continue;
    int sobj = I.s_obj[c - I.A];
    auto oit = orows_of_obj.find(sobj);
    if (oit == orows_of_obj.end()) continue;
    for (int rw : oit->second) {
      auto& ids = by_orow[rw];
      set<int> asup; bool ok = true;
      for (int a : ids) for (auto& x : free[a]) { if (x.size() != 1) ok = false; else asup.insert(x[0]); }
      if (!ok || asup != sups) continue;
      bool anytrue = false;
      for (int j = I.row_p[rw]; j < I.row_p[rw + 1]; j++) { int a = I.row_a[j]; if (s.inA[a] && s.truth(a) == 1) anytrue = true; }
      if (anytrue) continue;
      extra_lo[rw] = 1; absorbed.insert(c); break;
    }
  }
  if (!absorbed.empty()) {
    vector<int> fc;
    for (int c : fixed_conds) if (!absorbed.count(c)) fc.push_back(c);
    fixed_conds.swap(fc);
    s.st["absorbed_scopes"] += absorbed.size();
  }
  blap("absorb");
  // Lazy keys (scope-mismatched overlap): a key without M whose open
  // associations each rest on single free edges that are the only support
  // of exactly one association of another key in the network ("host").
  // Its object rows cannot be violated, so only its tuple rows matter;
  // they are removed from the network and enforced lazily in pricing.
  if (s.o.lazy) {
    unordered_map<int, vector<int>> occ_e;      // edge -> price conditions
    for (int c : net_assocs) { unordered_set<int> es; for (auto& x : free[c]) for (int e : x) es.insert(e); for (int e : es) occ_e[e].push_back(c); }
    for (int c : fixed_conds) { unordered_set<int> es; for (auto& x : free[c]) for (int e : x) es.insert(e); for (int e : es) occ_e[e].push_back(c); }
    map<int, vector<int>> by_key;
    for (int a : net_assocs) by_key[I.a_key[a]].push_back(a);
    unordered_set<int> lazy_assocs;
    // host of an edge: the unique network association of a singleton key
    // whose only support is the edge
    unordered_map<int,int> host_e;
    {
      unordered_map<int, vector<int>> on_e;      // edge -> single-support network associations on it
      for (int a : net_assocs) { auto& fr = free[a]; if (fr.size() == 1 && fr[0].size() == 1) on_e[fr[0][0]].push_back(a); }
      for (auto& [e, as] : on_e) {
        int h = -1, ns = 0;
        for (int a : as) if (I.kS[I.a_key[a]]) { h = a; ns++; }
        if (ns == 1) host_e[e] = h;                         // the singleton-key association
        else if (ns == 0 && as.size() == 2) host_e[e] = -2; // decided per lazy association below
      }
    }
    // candidate lazy keys: every association rests on hosted edges of another key
    set<int> elig;
    unordered_map<int, vector<int>> hosts;
    for (auto& [k, ids] : by_key) {
      if (by_key.size() < 2) break;
      bool ok = true;
      for (int a : ids) {
        int orow = I.orow[a];
        bool obind = s.rr_lo[orow] > 0 || s.rr_hi[orow] < (int)s.ropen(orow).size() || extra_lo.count(orow);
        if (obind && free[a].size() != 1) { ok = false; break; }
        vector<int> hs;
        for (auto& x : free[a]) {
          if (x.size() != 1) { ok = false; break; }
          auto it = host_e.find(x[0]);
          if (it == host_e.end() || it->second == -1) { ok = false; break; }
          int h = it->second;
          if (h == -2) {                       // two non-singleton associations: the other one hosts
            h = -1;
            for (int c : occ_e[x[0]]) if (c != a && c < I.A) { auto& fc = free[c]; if (fc.size() == 1 && fc[0].size() == 1) h = c; }
            if (h < 0) { ok = false; break; }
          }
          if (I.a_key[h] == k) { ok = false; break; }
          hs.push_back(h);
        }
        if (!ok) { if (DBG) { fprintf(stderr, "stage1 key %d assoc %d nsup %zu:", k, a, free[a].size()); for (auto& x : free[a]) { fprintf(stderr, " [%zu", x.size()); if (x.size()==1) { auto it = host_e.find(x[0]); fprintf(stderr, " host %d", it == host_e.end() ? -9 : it->second); } fprintf(stderr, "]"); } fprintf(stderr, "\n"); } break; }
        hosts[a] = hs;
      }
      if (ok) elig.insert(k);
    }
    // two candidates that host each other: the larger key stays in the
    // network as host, the smaller one goes lazy
    {
      set<int> drop;
      for (int k : elig) for (int a : by_key[k]) for (int h : hosts[a]) {
        int k2 = I.a_key[h];
        if (k2 != k && elig.count(k2)) drop.insert(by_key[k].size() >= by_key[k2].size() ? k : k2);
      }
      for (int k : drop) elig.erase(k);
    }
    // every other condition on a lazy edge must be its host or a lazy association
    bool changed = true;
    while (changed) {
      changed = false;
      for (auto it = elig.begin(); it != elig.end();) {
        int k = *it; bool ok = true;
        for (int a : by_key[k]) {
          for (auto& x : free[a]) {
            int e = x[0];
            for (int c : occ_e[e]) {
              if (c == a || find(hosts[a].begin(), hosts[a].end(), c) != hosts[a].end()) continue;
              if (c < I.A && elig.count(I.a_key[c]) && find(net_assocs.begin(), net_assocs.end(), c) != net_assocs.end()) continue;
              if (DBG) fprintf(stderr, "stage2 key %d assoc %d blocked by cond %d (%s key %d req %d)\n", k, a, c, c < I.A ? "assoc" : "scope", c < I.A ? I.a_key[c] : I.s_key[c - I.A], (int)s.req[c]);
              ok = false; break;
            }
            if (!ok) break;
          }
          if (!ok) break;
        }
        // a host cannot be lazy
        if (ok) for (auto& [a2, hs] : hosts) if (elig.count(I.a_key[a2])) for (int h : hs) if (I.a_key[h] == k) ok = false;
        if (ok && DBG) fprintf(stderr, "lazy key %d ok\n", k);
        if (!ok && DBG) fprintf(stderr, "lazy key %d rejected\n", k);
        if (!ok) { it = elig.erase(it); changed = true; } else ++it;
      }
    }
    for (int k : elig) {
      for (int a : by_key[k]) {
        lazy_assocs.insert(a); lazy_hosts[a] = hosts[a];
        row_lazy[I.trow[a]].push_back(a);
        int orow = I.orow[a];
        if (s.rr_lo[orow] > 0 || s.rr_hi[orow] < (int)s.ropen(orow).size() || extra_lo.count(orow)) row_lazy[orow].push_back(a);
      }
      s.st["lazy_keys"]++;
    }
    if (!lazy_assocs.empty()) {
      vector<int> na;
      for (int a : net_assocs) if (!lazy_assocs.count(a)) na.push_back(a);
      net_assocs.swap(na);
      for (auto& [r, v] : row_lazy) lazy_rows.push_back(r);
      sort(lazy_rows.begin(), lazy_rows.end());
    }
  }
  blap("lazy");
  price_conds = net_assocs;
  price_conds.insert(price_conds.end(), fixed_conds.begin(), fixed_conds.end());
  unordered_map<int,int> occ;
  for (int c : price_conds) { unordered_set<int> es; for (auto& x : free[c]) for (int e : x) es.insert(e); for (int e : es) occ[e]++; }
  auto coupling = [&]() {
    unordered_map<int,int> oc, multi;
    for (int c : price_conds) {
      unordered_set<int> es;
      for (auto& x : free[c]) {
        int cnt = 0; for (int e : x) if (!Jset.count(e)) cnt++;
        if (cnt >= 2) for (int e : x) if (!Jset.count(e)) multi[e]++;
        for (int e : x) if (!Jset.count(e)) es.insert(e);
      }
      for (int e : es) oc[e]++;
    }
    vector<pair<int,int>> outv;
    unordered_set<int> keys;
    for (auto& [e, v] : oc) keys.insert(e);
    for (auto& [e, v] : multi) keys.insert(e);
    for (int e : keys) { int o = oc.count(e) ? oc[e] : 0, m = multi.count(e) ? multi[e] : 0; if (o >= 2 || m > 0) outv.push_back({o + m, e}); }
    return outv;
  };
  while (true) {
    auto cp = coupling();
    if (cp.empty()) break;
    if ((int)J.size() > s.o.branch_limit) { for (auto& [sc, e] : cp) { J.push_back(e); Jset.insert(e); } break; }
    pair<int,int> best = cp[0];
    for (auto& x : cp) if (x.first > best.first || (x.first == best.first && x.second < best.second)) best = x;
    J.push_back(best.second); Jset.insert(best.second);
  }
  blap("coupling");
  s.st["max_h"] = max(s.st["max_h"], (ll)J.size());
  s.st["sum_h"] += J.size();
  use_ilp = (int)J.size() > s.o.branch_limit;
  if (use_ilp) { s.st["ilp_groups"]++; return; }
  for (int c : price_conds) {
    vector<pair<int, vector<int>>> lst;
    for (auto& x : free[c]) {
      int rest = -1, nrest = 0; vector<int> jj;
      for (int e : x) { if (Jset.count(e)) jj.push_back(e); else { rest = e; nrest++; } }
      if (nrest > 1) throw runtime_error("F1 violated after branching");
      lst.push_back({rest, jj});
    }
    csup[c] = lst;
  }
  for (int e : edges) if (!Jset.count(e) && !occ.count(e)) keyfree.push_back(e);
  blap("csup");
  if (s.o.witness_classes) {
    unordered_map<int,int> host_of_edge;      // edge -> net association whose only support is it
    for (int a : net_assocs) {
      auto& fr = free[a];
      if (fr.size() == 1 && fr[0].size() == 1) {
        int e = fr[0][0];
        if (host_of_edge.count(e)) host_of_edge[e] = -1; else host_of_edge[e] = a;
      }
    }
    detect_witness_classes(host_of_edge);
  }
  // network
  unordered_map<long long,int> node;    // key: kind<<40 | id
  int nn = 2;
  auto nd = [&](ll key) { auto it = node.find(key); if (it != node.end()) return it->second; node[key] = nn; return nn++; };
  const ll OBJ = 1LL << 40, TUP = 2LL << 40, CRS = 3LL << 40;
  struct A { int u, v, lo, hi, a; };
  vector<A> arcs;
  unordered_map<int, vector<int>> objs;
  for (int a : net_assocs) objs[I.orow[a]].push_back(a);
  set<int> tup_rows;
  for (auto& [rw, ids] : objs) for (int a : ids) { arcs.push_back({nd(OBJ | rw), nd(TUP | I.trow[a]), 0, 1, a}); tup_rows.insert(I.trow[a]); }
  for (auto& [rw, ids] : objs) {
    int lo = s.lo_of(rw), hi = s.hi_of(rw);
    if (extra_lo.count(rw)) lo = max(lo, 1);
    arcs.push_back({0, nd(OBJ | rw), lo, hi, -1});
  }
  // tuple rows of coarsening keys: map tuple id of key2 to its tuple row
  vector<int> coarse_rows_used;
  for (int tr : tup_rows) {
    int hi = s.hi_of(tr);
    // key and tuple of this tuple row: from any member assoc
    int a0 = I.row_a[I.row_p[tr]];
    int k = I.a_key[a0], tup = I.a_tup[a0];
    bool routed = false;
    for (auto& [k2, kg] : coarse) {
      if (kg.first != k) continue;
      auto it = kg.second.find(tup);
      if (it == kg.second.end()) continue;
      // tuple row of (k2, g(tup)): stored in coarse_trow
      int r2 = (*CTROW)[((ll)k2 << 32) | (unsigned)it->second];
      arcs.push_back({nd(TUP | tr), nd(CRS | r2), 0, hi, -1});
      coarse_rows_used.push_back(r2);
      routed = true;
    }
    if (!routed) {
      auto ci = class_of_trow.find(tr);
      if (ci != class_of_trow.end()) arcs.push_back({nd(TUP | tr), nd((4LL << 40) | ci->second), 0, hi, -1});
      else arcs.push_back({nd(TUP | tr), 1, 0, hi, -1});
    }
  }
  for (size_t ci = 0; ci < class_cap.size(); ci++) arcs.push_back({nd((4LL << 40) | ci), 1, 0, class_cap[ci], -1});
  sort(coarse_rows_used.begin(), coarse_rows_used.end());
  coarse_rows_used.erase(unique(coarse_rows_used.begin(), coarse_rows_used.end()), coarse_rows_used.end());
  for (int r2 : coarse_rows_used) arcs.push_back({nd(CRS | r2), 1, 0, s.hi_of(r2), -1});
  net = new Net(nn);
  vector<int> f0;
  for (auto& x : arcs) { int ax = net->arc(x.u, x.v, x.lo, x.hi); if (x.a >= 0) arc_of[x.a] = ax; }
  net->arc(1, 0, 0, net_assocs.size() + 1);
  f0.assign(net->u.size(), 0);
  for (auto& [a, ax] : arc_of) f0[ax] = s.init_truth(a);
  // structural flows: s->obj, tup->(t|coarse), coarse->t, t->s
  auto inflow = [&](int x) { int t = 0; for (int b : net->inn[x]) t += f0[b]; return t; };
  auto outflow = [&](int x) { int t = 0; for (int b : net->out[x]) t += f0[b]; return t; };
  vector<char> is_assoc_arc(net->u.size(), 0);
  for (auto& [a, ax] : arc_of) is_assoc_arc[ax] = 1;
  vector<char> is_coarse(nn, 0);
  for (auto& [key, id] : node) if ((key >> 40) == 3 || (key >> 40) == 4) is_coarse[id] = 1;
  for (int pass = 0; pass < 4; pass++)
    for (size_t ax = 0; ax < net->u.size(); ax++) {
      if (is_assoc_arc[ax]) continue;
      int u = net->u[ax], v = net->v[ax];
      int rank = (u == 0) ? 0 : (u == 1 && v == 0) ? 4 : (is_coarse[u] ? 2 : 1);
      if (rank != pass && !(pass == 3 && rank == 4)) continue;
      if (rank == 0) f0[ax] = outflow(v);
      else if (rank == 1 || rank == 2) f0[ax] = inflow(u);
      else f0[ax] = inflow(1);
    }
  net->f0 = f0;
  unordered_set<int> T0; unordered_map<int,int> br0;
  for (int j : J) br0[j] = I.z0[j];
  vector<ll> c0; ll k0;
  if (!costs(T0, br0, c0, k0)) throw runtime_error("base infeasible");
  if (!scratch_only) {
    ll tot = k0; for (size_t a = 0; a < c0.size(); a++) tot += c0[a] * f0[a];
    if (tot != 0) throw runtime_error("base cost nonzero");
    for (size_t ax = 0; ax < f0.size(); ax++) if (f0[ax] < net->lo[ax] || f0[ax] > net->hi[ax]) throw runtime_error("f0 bounds");
  }
  blap("net");
  net->c0 = c0;
  net->finit = f0;
  need_rebase = scratch_only && s.o.incremental;   // done on the first request
  for (int cd : price_conds) {
    unordered_set<int> es;
    for (auto& [e, jj] : csup[cd]) { if (e >= 0) es.insert(e); for (int j : jj) es.insert(j); }
    for (int e : es) edge_conds[e].push_back(cd);
  }
  {
    ll d0, d1;
    for (int cd : fixed_conds) { cond_prices(cd, T0, br0, d0, d1, nullptr, nullptr); base_part[cd] = S->req[cd] == 1 ? d1 : d0; }
    for (auto& [a, ax] : arc_of) {
      cond_prices(a, T0, br0, d0, d1, nullptr, nullptr);
      base_part[a] = d1 >= INF ? d0 : (d0 >= INF ? d1 + BIG : d0);
    }
    base_const = k0;
    base_ready = true;
  }
  blap("basecache");
}

void Group::detect_coarsening(unordered_set<int>& coarse_assocs, const vector<int>& unknown) {
  Solver& s = *S; const In& I = s.I;
  auto& free = s.cond_free;
  map<int, vector<int>> by_key;
  for (int a : unknown) by_key[I.a_key[a]].push_back(a);
  for (auto& [k2, ids2] : by_key) {
    for (auto& [k1, ids1] : by_key) {
      if (k1 == k2 || !I.kS[k1] || coarse.count(k1) || coarse.count(k2) || no_coarsen.count(k1)) continue;
      // one coarsened key per base key, and no chains: a tuple node of k1
      // routes its whole flow through one coarse node, so a second key
      // coarsened into k1 (or into k2) would only see part of the flow
      bool used = false;
      for (auto& [kk, kg] : coarse) if (kg.first == k1 || kg.first == k2) used = true;
      if (used) continue;
      if (I.kM[k2] && !I.kM[k1]) continue;
      set<int> objs1, objs2;
      for (int a : ids1) objs1.insert(I.a_obj[a]);
      for (int a : ids2) objs2.insert(I.a_obj[a]);
      if (!includes(objs1.begin(), objs1.end(), objs2.begin(), objs2.end())) continue;
      set<int> missing;
      set_difference(objs1.begin(), objs1.end(), objs2.begin(), objs2.end(), inserter(missing, missing.begin()));
      if (!missing.empty()) {
        if (I.kM[k2]) continue;
        bool ok = true;
        for (int o : missing) if (!binary_search(I.ko + I.ko_p[k2], I.ko + I.ko_p[k2 + 1], o)) { ok = false; break; }
        if (!ok) continue;
      }
      bool ok = true;
      for (int a : ids2) for (auto& x : free[a]) if (x.size() != 1) ok = false;
      for (int a : ids1) for (auto& x : free[a]) if (x.size() != 1) ok = false;
      if (!ok) continue;
      map<pair<int,int>, int> edge_to_t1;
      for (int a : ids1) for (auto& x : free[a]) edge_to_t1[{I.a_obj[a], x[0]}] = I.a_tup[a];
      unordered_map<int,int> g;
      map<pair<int,int>, set<int>> sup2, sup1;
      for (int a : ids2) {
        for (auto& x : free[a]) {
          auto it = edge_to_t1.find({I.a_obj[a], x[0]});
          if (it == edge_to_t1.end()) { ok = false; break; }
          int t1 = it->second;
          auto gi = g.find(t1);
          if (gi != g.end() && gi->second != I.a_tup[a]) { ok = false; break; }
          g[t1] = I.a_tup[a];
          sup2[{I.a_obj[a], I.a_tup[a]}].insert(x[0]);
        }
        if (!ok) break;
      }
      if (!ok) continue;
      for (int a : ids1) if (missing.count(I.a_obj[a]) && g.count(I.a_tup[a])) { ok = false; break; }
      if (!ok) continue;
      for (int a : ids1) {
        if (missing.count(I.a_obj[a])) continue;
        auto gi = g.find(I.a_tup[a]);
        if (gi != g.end()) { for (auto& x : free[a]) sup1[{I.a_obj[a], gi->second}].insert(x[0]); }
        else if (I.kM[k2]) ok = false;
      }
      if (!ok || sup1 != sup2) continue;
      // record tuple rows of k2's tuples
      for (int a : ids2) (*CTROW)[((ll)k2 << 32) | (unsigned)I.a_tup[a]] = I.trow[a];
      coarse[k2] = {k1, g};
      for (int a : ids2) coarse_assocs.insert(a);
      s.st["coarsened"]++;
      break;
    }
  }
}


void Group::detect_witness_classes(const unordered_map<int,int>& host_of_edge) {
  Solver& s = *S; const In& I = s.I;
  // internal pair witnesses on hosted edges of one key, across tuple rows
  unordered_map<int,int> par;
  function<int(int)> fd = [&](int x) { auto it = par.find(x); if (it == par.end()) { par[x] = x; return x; } while (par[x] != x) { par[x] = par[par[x]]; x = par[x]; } return x; };
  set<pair<int,int>> pairs;                       // assoc pairs (a < b) that are witnesses
  unordered_map<int, vector<int>> wit_of_root;
  vector<int> cand;
  for (int e : visible) for (int w : s.Iinc[e]) cand.push_back(w);
  sort(cand.begin(), cand.end()); cand.erase(unique(cand.begin(), cand.end()), cand.end());
  vector<pair<int, pair<int,int>>> wl;
  for (int w : cand) {
    auto& r = s.R[w];
    if (r.size() != 2 || !eset.count(r[0]) || !eset.count(r[1])) continue;
    auto h0 = host_of_edge.find(r[0]), h1 = host_of_edge.find(r[1]);
    if (h0 == host_of_edge.end() || h1 == host_of_edge.end() || h0->second < 0 || h1->second < 0) continue;
    int a = h0->second, b = h1->second;
    if (I.a_key[a] != I.a_key[b]) continue;
    if (I.trow[a] == I.trow[b]) {
      // both edges are the only supports of associations with the same
      // tuple: the key's E row forbids both active, so every plan covers w
      if (s.hi_of(I.trow[a]) <= 1) auto_cov.insert(w);
      continue;
    }
    pairs.insert({min(a, b), max(a, b)});
    int ta = fd(I.trow[a]), tb = fd(I.trow[b]); if (ta != tb) par[ta] = tb;
    wl.push_back({w, {a, b}});
  }
  if (DBG) fprintf(stderr, "pairs=%zu wl=%zu cand=%zu\n", pairs.size(), wl.size(), cand.size());
  if (pairs.empty()) return;
  // members of each candidate class
  unordered_map<int, vector<int>> trows_of;
  for (auto& [t, _] : par) trows_of[fd(t)].push_back(t);
  unordered_map<int, vector<int>> by_trow;
  int key = -1;
  for (int a : net_assocs) by_trow[I.trow[a]].push_back(a);
  unordered_map<int,int> class_id;
  for (auto& [root, trs] : trows_of) {
    // the key must not be coarsened into another (its tuple rows route to t)
    int a0 = -1;
    for (int t : trs) if (by_trow.count(t)) { a0 = by_trow[t][0]; break; }
    if (a0 < 0) continue;
    key = I.a_key[a0];
    bool ok = true;
    for (auto& [k2, kg] : coarse) if (kg.first == key) ok = false;
    if (!ok) continue;
    // completeness: every cross-tuple pair of hosted associations in the class is a witness
    ll expect = 0, found = 0; vector<ll> sizes;
    for (int t : trs) {
      auto it = by_trow.find(t);
      ll n = 0;
      if (!s.rin(t)) { ok = false; break; }
      if (it != by_trow.end()) for (int a : it->second) {
        auto& fr = s.cond_free[a];
        if (!(fr.size() == 1 && fr[0].size() == 1) || host_of_edge.at(fr[0][0]) != a || I.a_key[a] != key) { ok = false; break; }
        n++;
      }
      sizes.push_back(n);
    }
    if (!ok) continue;
    ll tot = 0; for (ll n : sizes) tot += n;
    for (ll n : sizes) expect += n * (tot - n);
    expect /= 2;
    set<int> tset(trs.begin(), trs.end());
    for (auto& [a, b] : pairs) if (tset.count(I.trow[a]) && tset.count(I.trow[b])) found++;
    if (DBG) fprintf(stderr, "class trs=%zu expect=%lld found=%lld\n", trs.size(), expect, found);
    if (found != expect) continue;
    // known-true associations of the class occupy capacity
    int known = 0;
    for (int t : trs) known += I.row_hi[t] - s.rr_hi[t];
    if (known > 1) continue;
    int cid = class_cap.size();
    class_cap.push_back(1 - known);
    for (int t : trs) class_of_trow[t] = cid;
    class_id[root] = cid;
  }
  if (class_cap.empty()) return;
  for (auto& [w, ab] : wl) if (class_of_trow.count(I.trow[ab.first])) auto_cov.insert(w);
  scratch_only = true; has_classes = true;
  s.st["witness_classes"] += class_cap.size();
}

pair<ll,ll> Group::edge_costs(int e, const unordered_set<int>& T) {
  const In& I = S->I;
  int z0 = I.z0[e];
  ll c0 = ((I.dom[e] & 1) && !keep.count(e)) ? (z0 == 1 ? 1 : 0) : INF;
  ll c1 = ((I.dom[e] & 2) && !T.count(e)) ? (z0 == 0 ? 1 : 0) : INF;
  return {c0, c1};
}

void Group::cond_prices(int c, const unordered_set<int>& T, const unordered_map<int,int>& br,
                        ll& d0, ll& d1, vector<pair<int,int>>* s0, vector<pair<int,int>>* s1) {
  auto& lst = csup[c];
  bool true_sup = false;
  vector<int> es;
  // live free edges, each once, in order of first occurrence: one pass
  // over the supports (no sort), so the prices take time linear in them
  unordered_set<int> seen;
  for (auto& [e, jj] : lst) {
    bool dead = false;
    for (int j : jj) if (br.at(j) == 0) { dead = true; break; }
    if (dead) continue;
    if (e < 0) true_sup = true; else if (seen.insert(e).second) es.push_back(e);
  }
  vector<pair<ll,ll>> ec(es.size());
  for (size_t i = 0; i < es.size(); i++) ec[i] = edge_costs(es[i], T);
  if (true_sup) d0 = INF;
  else { d0 = 0; for (auto& x : ec) d0 = (d0 >= INF || x.first >= INF) ? INF : d0 + x.first; }
  ll base = 0; bool binf = false;
  for (auto& x : ec) { ll m = min(x.first, x.second); if (m >= INF) binf = true; else base += m; }
  int be = -1;
  if (true_sup) d1 = binf ? INF : base;
  else if (!es.empty()) {
    // one edge on, the others at their cheapest: base - min_i + on_i, in
    // time linear in the live supports (an edge that can be on has a
    // finite minimum, so binf means another edge has no feasible status)
    d1 = INF;
    if (!binf)
      for (size_t i = 0; i < es.size(); i++) {
        if (ec[i].second >= INF) continue;
        ll val = base - min(ec[i].first, ec[i].second) + ec[i].second;
        if (val < d1) { d1 = val; be = i; }
      }
  } else d1 = INF;
  if (s0) { s0->clear(); for (int e : es) s0->push_back({e, 0}); }
  if (s1) {
    s1->clear();
    for (size_t i = 0; i < es.size(); i++) s1->push_back({es[i], ((int)i == be) ? 1 : (ec[i].first <= ec[i].second ? 0 : 1)});
  }
}

void Group::affected(const unordered_set<int>& T, const unordered_map<int,int>& br, vector<int>& out) {
  const In& I = S->I;
  unordered_set<int> seen;
  auto add_edge = [&](int e) { auto it = edge_conds.find(e); if (it != edge_conds.end()) for (int cd : it->second) if (seen.insert(cd).second) out.push_back(cd); };
  for (int e : T) add_edge(e);
  for (int e : keep) add_edge(e);
  for (int j : J) if (br.at(j) != I.z0[j]) add_edge(j);
}

bool Group::costs(const unordered_set<int>& T, const unordered_map<int,int>& br, vector<ll>& c, ll& cnst) {
  const In& I = S->I;
  ll d0, d1;
  if (!base_ready) {      // full computation (base)
    c.assign(net->u.size(), 0);
    cnst = 0;
    for (int j : J) if (br.at(j) != I.z0[j]) cnst++;
    for (int cd : fixed_conds) {
      cond_prices(cd, T, br, d0, d1, nullptr, nullptr);
      ll d = S->req[cd] == 1 ? d1 : d0;
      if (d >= INF) return false;
      cnst += d;
    }
    for (int e : keyfree) {
      if (T.count(e)) { auto ec = edge_costs(e, T); if (ec.first >= INF) return false; cnst += ec.first; }
      else if (keep.count(e)) { auto ec = edge_costs(e, T); if (ec.second >= INF) return false; cnst += ec.second; }
    }
    if (!orphan_costs(T, br, cnst, nullptr)) return false;
    for (auto& [a, ax] : arc_of) {
      cond_prices(a, T, br, d0, d1, nullptr, nullptr);
      if (d0 >= INF && d1 >= INF) return false;
      if (d1 >= INF) { c[ax] = BIG; cnst += d0; }
      else if (d0 >= INF) { c[ax] = -BIG; cnst += d1 + BIG; }
      else { c[ax] = d1 - d0; cnst += d0; }
    }
    return true;
  }
  // delta from the base: only conditions touching requested or re-branched edges change
  c = net->c0;
  cnst = base_const;
  for (int j : J) if (br.at(j) != I.z0[j]) cnst++;
  for (int e : keyfree) {
    if (T.count(e)) { auto ec = edge_costs(e, T); if (ec.first >= INF) return false; cnst += ec.first; }
    else if (keep.count(e)) { auto ec = edge_costs(e, T); if (ec.second >= INF) return false; cnst += ec.second; }
  }
  if (!orphan_costs(T, br, cnst, nullptr)) return false;
  vector<int> aff; affected(T, br, aff);
  for (int cd : aff) {
    cnst -= base_part[cd];
    cond_prices(cd, T, br, d0, d1, nullptr, nullptr);
    auto it = arc_of.find(cd);
    if (it == arc_of.end()) {
      ll d = S->req[cd] == 1 ? d1 : d0;
      if (d >= INF) return false;
      cnst += d;
    } else {
      int ax = it->second;
      if (d0 >= INF && d1 >= INF) return false;
      if (d1 >= INF) { c[ax] = BIG; cnst += d0; }
      else if (d0 >= INF) { c[ax] = -BIG; cnst += d1 + BIG; }
      else { c[ax] = d1 - d0; cnst += d0; }
    }
  }
  return true;
}

void Group::decode(const unordered_set<int>& T, const unordered_map<int,int>& br, const vector<int>& flow,
                   unordered_map<int,int>& z) {
  // only edges whose status can differ from z0 are recorded: branched
  // edges, conditions touching the request or re-branched edges, arcs
  // whose flow differs from the base flow, and requested key-free edges
  z.clear();
  for (int j : J) z[j] = br.at(j);
  ll d0, d1; vector<pair<int,int>> s0, s1;
  vector<int> aff; affected(T, br, aff);
  unordered_set<int> done;
  for (int cd : aff) {
    done.insert(cd);
    cond_prices(cd, T, br, d0, d1, &s0, &s1);
    auto it = arc_of.find(cd);
    bool truth = it == arc_of.end() ? S->req[cd] == 1 : flow[it->second] == 1;
    for (auto& [e, v] : (truth ? s1 : s0)) z[e] = v;
  }
  for (auto& [a, ax] : arc_of) {
    if (flow[ax] == net->finit[ax] || done.count(a)) continue;
    cond_prices(a, T, br, d0, d1, &s0, &s1);
    for (auto& [e, v] : (flow[ax] == 1 ? s1 : s0)) z[e] = v;
  }
  for (int e : keyfree) { if (T.count(e)) z[e] = 0; else if (keep.count(e)) z[e] = 1; }
  ll dummy = 0;
  orphan_costs(T, br, dummy, &z);
}

bool Group::orphan_costs(const unordered_set<int>& T, const unordered_map<int,int>& br, ll& cnst,
                         unordered_map<int,int>* z) {
  // A requested (or kept) edge outside J that occurs in key supports, but
  // whose supports are all dead in this branch (a branched edge of each is
  // off), belongs to no condition that cond_prices prices: it is neither
  // key-free nor priced. Charge its required status here, exactly once
  // (after branching it lies in at most one price condition, by (F2)).
  // Without branched edges every support is live, so no edge is orphaned.
  if (J.empty()) return true;
  // Otherwise scan each condition of the requested and kept edges once and
  // collect its live free edges; each edge is then a constant-time lookup,
  // so the work is linear in the supports of these conditions.
  unordered_set<int> scanned, live;
  auto scan = [&](int e) {
    if (Jset.count(e)) return;
    auto it = edge_conds.find(e);
    if (it == edge_conds.end()) return;
    for (int cd : it->second) {
      if (!scanned.insert(cd).second) continue;
      for (auto& [r, jj] : csup[cd]) {
        if (r < 0) continue;
        bool dead = false;
        for (int j : jj) if (br.at(j) == 0) { dead = true; break; }
        if (!dead) live.insert(r);
      }
    }
  };
  for (int e : T) scan(e);
  for (int e : keep) scan(e);
  auto handle = [&](int e, int want) -> bool {
    if (Jset.count(e)) return true;
    if (!edge_conds.count(e)) return true;        // key-free: handled by the caller
    if (live.count(e)) return true;               // live: priced by cond_prices
    auto ec = edge_costs(e, T);
    ll c = want == 0 ? ec.first : ec.second;
    if (c >= INF) return false;
    cnst += c;
    if (z) (*z)[e] = want;
    return true;
  };
  for (int e : T) if (!handle(e, 0)) return false;
  for (int e : keep) if (!T.count(e) && !handle(e, 1)) return false;
  return true;
}

void Group::rebase() {
  // the initial assignment violates a witness-class capacity: solve the
  // base once, certify it with potentials, and price incrementally from it
  need_rebase = false;
  vector<int> fb;
  ll cb = net->solve_from(net->finit, net->c0, fb);
  vector<ll> pb;
  if (!fb.empty() && cb < INF && net->potentials(fb, net->c0, pb)) {
    net->f0 = fb; net->pi0 = pb; scratch_only = false;
    S->st["rebased_groups"]++;
  }
}

ll Group::price(const unordered_set<int>& T, unordered_map<int,int>& zbest) {
  Solver& s = *S; const In& I = s.I;
  s.tick();
  if (need_rebase) rebase();
  s.st["requests"]++;
  ll best = INF;
  int h = J.size();
  for (ll bits = 0; bits < (1LL << h); bits++) {
    unordered_map<int,int> br;
    bool okb = true;
    for (int i = 0; i < h; i++) {
      int b = (bits >> (h - 1 - i)) & 1;
      int j = J[i];
      br[j] = b;
      if (b == 1 && T.count(j)) okb = false;
      if (b == 0 && keep.count(j)) okb = false;
      if (!(I.dom[j] & (b ? 2 : 1))) okb = false;
    }
    if (!okb) continue;
    s.st["branches"]++;
    vector<ll> c; ll cnst;
    if (!costs(T, br, c, cnst)) continue;
    // depth-first branch and bound over violated lazy rows; a node forbids
    // the host arcs of some lazy associations (forcing them false) and
    // forces the host arc of others (forcing them true)
    struct Node { vector<int> forb, force; };
    vector<Node> stack{{}};
    while (!stack.empty()) {
      Node nd = move(stack.back()); stack.pop_back();
      vector<ll> cc = c; ll extra = 0;
      for (int ax : nd.forb) cc[ax] = BIG;
      for (int ax : nd.force) { cc[ax] = cc[ax] - BIG; extra += BIG; }
      vector<int> flow;
      auto ts0 = chrono::steady_clock::now();
      ll cost = (s.o.incremental && !scratch_only) ? net->solve_incremental(cc, flow) : net->solve_scratch(cc, flow);
      s.st[scratch_only ? "us_solve_scratch" : "us_solve_incr"] += chrono::duration_cast<chrono::microseconds>(chrono::steady_clock::now() - ts0).count();
      s.st["net_arcs_max"] = max(s.st["net_arcs_max"], (ll)net->u.size());
      if (lazy_rows.size()) s.st["lazy_nodes"]++;
      if (flow.empty() || cost >= INF) continue;
      ll total = cost + cnst + extra;
      if (total >= BIG / 2 || total >= best) continue;
      auto on = [&](int a) { for (int hst : lazy_hosts[a]) if (flow[arc_of[hst]]) return true; return false; };
      bool branched = false;
      for (int r : lazy_rows) {
        vector<int> tr, fr;
        for (int a : row_lazy[r]) (on(a) ? tr : fr).push_back(a);
        int lo = I.row_isobj[r] ? max(s.lo_of(r), extra_lo.count(r) ? 1 : 0) : 0, hi = s.hi_of(r);
        if ((int)tr.size() > hi) {                   // too many: forbid one of two
          int va = tr[0], vb = (hi > 0 && tr.size() > 1) ? tr[1] : -1;
          for (int x : {vb, va}) {
            if (x < 0) continue;
            Node ch = nd; for (int hst : lazy_hosts[x]) ch.forb.push_back(arc_of[hst]);
            stack.push_back(move(ch));
          }
          branched = true; break;
        }
        if ((int)tr.size() < lo) {                   // too few: force one candidate
          for (int x : fr) {
            int ax = arc_of[lazy_hosts[x][0]];
            if (find(nd.forb.begin(), nd.forb.end(), ax) != nd.forb.end()) continue;
            Node ch = nd; ch.force.push_back(ax);
            stack.push_back(move(ch));
          }
          branched = true; break;
        }
      }
      if (!branched) { best = total; decode(T, br, flow, zbest); }
    }
  }
  return best;
}

vector<int> Group::coverage(const unordered_map<int,int>& z) {
  const In& I = S->I;
  set<int> cov;
  for (int e : visible) {
    auto it = z.find(e);
    int v = it == z.end() ? I.z0[e] : it->second;
    if (v == 0) for (int w : S->Iinc[e]) cov.insert(w);
  }
  return vector<int>(cov.begin(), cov.end());
}

static bool subset(const vector<int>& a, const vector<int>& b) {   // sorted a subset of sorted b
  return includes(b.begin(), b.end(), a.begin(), a.end());
}

vector<Plan> Solver::menu(Group& G) {
  vector<Plan> plans;
  unordered_map<int,int> z0m;
  if (!G.has_classes) plans.push_back({0, G.coverage(z0m), {}});
  vector<int> F;
  for (int e : G.visible) { bool f = false; for (int j : Iinc[e]) if (R[j].size() == 1) f = true; if (f) F.push_back(e); }
  sort(F.begin(), F.end());
  set<int> covF(G.auto_cov.begin(), G.auto_cov.end());
  for (int e : F) for (int j : Iinc[e]) covF.insert(j);
  unordered_map<int, vector<int>> inc;
  vector<int> cands;
  for (int e : G.visible) {
    if (binary_search(F.begin(), F.end(), e)) continue;
    vector<int> rest;
    for (int j : Iinc[e]) if (!covF.count(j)) rest.push_back(j);
    sort(rest.begin(), rest.end()); rest.erase(unique(rest.begin(), rest.end()), rest.end());
    if (!rest.empty()) { inc[e] = rest; cands.push_back(e); }
  }
  sort(cands.begin(), cands.end());
  st["forced_request_edges"] += F.size();
  vector<int> U;
  { set<int> u; for (int e : G.visible) for (int j : Iinc[e]) u.insert(j); U.assign(u.begin(), u.end()); }
  auto comparable0 = [&](int a, int b) { return subset(inc[a], inc[b]) || subset(inc[b], inc[a]); };
  {
    // cheap test before any pricing: far too many antichains even without
    // pruning means the group goes to plan selection directly
    long cnt = 0; long cap = (long)o.antichain_limit * 16;
    vector<int> cur0;
    function<void(int)> count = [&](int start) {
      for (int k = start; k < (int)cands.size() && cnt <= cap; k++) {
        int e = cands[k]; bool comp = false;
        for (int f : cur0) if (comparable0(e, f)) { comp = true; break; }
        if (comp) continue;
        cur0.push_back(e); if (cur0.size() >= 2) cnt++; count(k + 1); cur0.pop_back();
      }
    };
    count(0);
    if (cnt > cap) { st["wide_groups"]++; st["wide_early"]++; throw Wide(); }
  }
  ll best_full = INF;
  auto add = [&](const vector<int>& T) -> ll {
    unordered_set<int> Ts(T.begin(), T.end());
    unordered_map<int,int> z;
    ll cost = G.price(Ts, z);
    if (cost >= INF) return INF;
    auto cov = G.coverage(z);
    if (subset(U, cov)) best_full = min(best_full, cost);
    plans.push_back({cost, cov, z});
    return cost;
  };
  if (!F.empty() || G.has_classes) add(F);
  unordered_map<int, ll> single;
  for (int e : cands) { vector<int> T = F; T.push_back(e); single[e] = add(T); }
  auto comparable = [&](int a, int b) { return subset(inc[a], inc[b]) || subset(inc[b], inc[a]); };
  int priced = 0; int width = cands.empty() ? 0 : 1;
  vector<int> cur;
  {
    // Count the antichains of size >= 2 that survive the pruning bound
    // known after the single-edge requests; give wide groups to plan
    // selection before pricing any of them.
    long cnt = 0;
    function<void(int, ll)> count = [&](int start, ll lb) {
      for (int k = start; k < (int)cands.size() && cnt <= o.antichain_limit; k++) {
        int e = cands[k]; bool comp = false;
        for (int f : cur) if (comparable(e, f)) { comp = true; break; }
        if (comp) continue;
        ll nlb = max(lb, single[e]);
        if (nlb >= best_full) continue;
        cur.push_back(e); if (cur.size() >= 2) cnt++; count(k + 1, nlb); cur.pop_back();
      }
    };
    count(0, 0);
    if (cnt > o.antichain_limit) { st["wide_groups"]++; throw Wide(); }
  }
  function<void(int, ll)> rec = [&](int start, ll lb) {
    for (int k = start; k < (int)cands.size(); k++) {
      int e = cands[k];
      bool comp = false;
      for (int f : cur) if (comparable(e, f)) { comp = true; break; }
      if (comp) continue;
      ll nlb = max(lb, single[e]);
      if (nlb >= best_full) { st["pruned_requests"]++; continue; }
      cur.push_back(e);
      if (++priced > o.antichain_limit) { st["wide_groups"]++; throw Wide(); }
      width = max(width, (int)cur.size());
      vector<int> T = F; T.insert(T.end(), cur.begin(), cur.end());
      add(T);
      rec(k + 1, nlb);
      cur.pop_back();
    }
  };
  for (int k = 0; k < (int)cands.size(); k++) {
    int e = cands[k];
    if (single[e] < best_full) { cur = {e}; rec(k + 1, single[e]); cur.clear(); }
  }
  st["max_width"] = max(st["max_width"], (ll)width);
  sort(plans.begin(), plans.end(), [](const Plan& a, const Plan& b) {
    return a.cost != b.cost ? a.cost < b.cost : a.cov.size() > b.cov.size(); });
  vector<Plan> kept;
  for (auto& p : plans) {
    bool dom = false;
    for (auto& q : kept) if (q.cost <= p.cost && subset(p.cov, q.cov)) { dom = true; break; }
    if (!dom) kept.push_back(move(p));
  }
  st["plans"] += kept.size();
  st["dijkstra"] += G.net->st_dijkstra; st["flow_fallbacks"] += G.net->st_fallback;
  return kept;
}


// ------------------------------------------------------------- plan selection
// Builds the selection program (Equation 4) natively. Components of the
// group-witness graph are solved by enumeration when small; the others
// form one joint program (blocks that do not interact), returned as
// arrays for HiGHS. Groups without a menu ("phys") enter it with their
// edge-level constraints (the complete integer program, respg/ilp.py,
// restricted to the group).
struct Model {
  vector<double> lb, ub, cost;
  vector<double> rlo, rhi;
  vector<ll> starts; vector<int> idx; vector<double> val;
  vector<int> vtype; vector<ll> va, vb;      // 0: edge z (edge), 1: plan y (menu, plan), 2: aux
  int var(double l, double u, double c, int t, ll a, ll b) {
    lb.push_back(l); ub.push_back(u); cost.push_back(c); vtype.push_back(t); va.push_back(a); vb.push_back(b);
    return lb.size() - 1;
  }
  void row(vector<pair<int,double>> co, double lo, double hi) {
    sort(co.begin(), co.end());
    starts.push_back(idx.size());
    for (size_t i = 0; i < co.size(); i++) {
      if (i + 1 < co.size() && co[i + 1].first == co[i].first) { co[i + 1].second += co[i].second; continue; }
      if (co[i].second != 0) { idx.push_back(co[i].first); val.push_back(co[i].second); }
    }
    rlo.push_back(lo); rhi.push_back(hi);
  }
};
static const double HINF = 1e30;


// ------------------------------------------------------- combinatorial master
// Exact branch and bound for one component of the plan-selection program
// (Equation 4) whose groups all have candidate sets: choose one plan per group so that
// every witness is covered, at minimum cost. Bound: the plan of each
// unassigned group costs at least its cheapest allowed plan, plus a dual
// ascent on the covering relaxation (every plan's residual cost bounds the
// duals of the witnesses it covers). Branching: the uncovered witness with
// the fewest options; children choose one option each and forbid the
// earlier ones (disjoint). Returns false if the node budget is exhausted.
struct MasterBB {
  int G, W;
  vector<vector<ll>> cost;                 // [g][p]
  vector<vector<vector<int>>> cov;         // [g][p] -> witnesses
  vector<vector<pair<int,int>>> opts;      // [w] -> (g, p) covering w
  vector<int> chosen; vector<vector<char>> forb;
  vector<int> covcnt;
  ll best = INF; vector<int> best_choice;
  ll nodes = 0, budget;
  bool aborted = false;
  ll min_allowed(int g) { ll m = INF; for (size_t p = 0; p < cost[g].size(); p++) if (!forb[g][p]) m = min(m, cost[g][p]); return m; }
  void assign(int g, int p, int d) { for (int w : cov[g][p]) covcnt[w] += d; }
  ll bound(ll base) {
    ll lb = base;
    vector<ll> mins(G);
    for (int g = 0; g < G; g++) if (chosen[g] < 0) { mins[g] = min_allowed(g); if (mins[g] >= INF) return INF; lb += mins[g]; }
    // dual ascent over uncovered witnesses, fewest options first
    vector<pair<int,int>> order;
    for (int w = 0; w < W; w++) if (!covcnt[w]) {
      int k = 0; for (auto& [g, p] : opts[w]) if (chosen[g] < 0 && !forb[g][p]) k++;
      if (k == 0) return INF;
      order.push_back({k, w});
    }
    sort(order.begin(), order.end());
    unordered_map<ll, ll> used;            // (g,p) -> dual mass charged
    for (auto& [k, w] : order) {
      ll y = INF;
      for (auto& [g, p] : opts[w]) {
        if (chosen[g] >= 0 || forb[g][p]) continue;
        ll key = ((ll)g << 32) | p;
        ll slack = cost[g][p] - mins[g] - used[key];
        y = min(y, slack);
      }
      if (y <= 0) continue;
      lb += y;
      for (auto& [g, p] : opts[w]) if (chosen[g] < 0 && !forb[g][p]) used[((ll)g << 32) | p] += y;
    }
    return lb;
  }
  void dfs(ll base) {
    if (aborted) return;
    if (++nodes > budget) { aborted = true; return; }
    ll lb = bound(base);
    if (lb >= best) return;
    int bw = -1, bk = INT_MAX;
    for (int w = 0; w < W; w++) if (!covcnt[w]) {
      int k = 0; for (auto& [g, p] : opts[w]) if (chosen[g] < 0 && !forb[g][p]) k++;
      if (k < bk) { bk = k; bw = w; }
    }
    if (bw < 0) {           // all covered: unassigned groups take their cheapest allowed plan
      ll tot = base; vector<int> ch = chosen;
      for (int g = 0; g < G; g++) if (ch[g] < 0) {
        ll m = INF; int mp = -1;
        for (size_t p = 0; p < cost[g].size(); p++) if (!forb[g][p] && cost[g][p] < m) { m = cost[g][p]; mp = p; }
        tot += m; ch[g] = mp;
      }
      if (tot < best) { best = tot; best_choice = ch; }
      return;
    }
    vector<pair<ll, pair<int,int>>> cand;
    for (auto& [g, p] : opts[bw]) if (chosen[g] < 0 && !forb[g][p]) cand.push_back({cost[g][p], {g, p}});
    sort(cand.begin(), cand.end());
    vector<pair<int,int>> undo;
    for (auto& [c, gp] : cand) {
      auto [g, p] = gp;
      if (!forb[g][p]) {
        chosen[g] = p; assign(g, p, +1);
        dfs(base + cost[g][p]);
        assign(g, p, -1); chosen[g] = -1;
      }
      if (!forb[g][p]) { forb[g][p] = 1; undo.push_back({g, p}); }
      if (aborted) break;
    }
    for (auto& [g, p] : undo) forb[g][p] = 0;
  }
};

static bool solve_master_bb(const vector<vector<Plan>>& menus, const vector<int>& gs, const vector<int>& ws,
                            ll budget, vector<int>& choice_out, ll& nodes_out) {
  MasterBB B;
  B.G = gs.size(); B.W = ws.size(); B.budget = budget;
  unordered_map<int,int> wl; for (int k = 0; k < (int)ws.size(); k++) wl[ws[k]] = k;
  B.cost.resize(B.G); B.cov.resize(B.G); B.opts.assign(B.W, {});
  B.forb.resize(B.G); B.chosen.assign(B.G, -1); B.covcnt.assign(B.W, 0);
  for (int i = 0; i < B.G; i++) {
    auto& m = menus[gs[i]];
    for (size_t p = 0; p < m.size(); p++) {
      B.cost[i].push_back(m[p].cost);
      vector<int> cv; for (int w : m[p].cov) { auto it = wl.find(w); if (it != wl.end()) cv.push_back(it->second); }
      for (int w : cv) B.opts[w].push_back({i, (int)p});
      B.cov[i].push_back(cv);
    }
    B.forb[i].assign(m.size(), 0);
  }
  B.dfs(0);
  nodes_out = B.nodes;
  if (B.aborted) return false;
  if (B.best >= INF) throw Infeasible();
  choice_out = B.best_choice;
  return true;
}

// ------------------------------------------------------- wide groups
// A group too wide for a menu (more than antichain_limit requests) is not
// expanded into its edge-level program. Its components of the
// plan-selection program are solved by a branch and bound in which the
// state of a wide group is its request T (visible edges forced absent)
// and its kept edges K (forced present); its cost at a node is price(T)
// under K, one flow. A price is the optimum of the group restricted by T
// and K, so it never decreases along a branch and the node's sum is a
// lower bound; the groups with menus are handled as in MasterBB. Branching
// on the uncovered witness with the fewest options: a plan of a group
// with a menu, or one of the witness's visible edges in a wide group;
// children are disjoint (an option explored first is forbidden, or kept,
// in its later siblings). A witness left uncovered by the current
// solutions keeps all its visible edges of a wide group present there, so
// keeping one of them never changes that group's optimum. If the budget
// (nodes plus prices) runs out, the component goes to the joint program.
// Components whose wide groups are small (fewer than wide_min edges in
// all, 10^4 by default) go to the joint program directly: their
// edge-level program is small (HiGHS solves it within a second on our
// workloads), and it proves infeasibility faster than an exhaustive search.
struct WideBB {
  Solver& S;
  int MG = 0, KG = 0, W = 0;
  vector<vector<ll>> cost;                 // menu groups: [i][p]
  vector<vector<vector<int>>> cov;         // [i][p] -> local witnesses
  vector<vector<pair<int,int>>> mopts;     // [w] -> (i, p)
  vector<vector<pair<int,int>>> wopts;     // [w] -> (k, edge)
  vector<int> chosen; vector<vector<char>> forb; vector<int> covcnt, wcovcnt;
  vector<Group*> G; vector<unordered_set<int>> T; vector<ll> wc;
  vector<unordered_map<int,int>> wz; vector<vector<int>> wcv;
  unordered_map<int,int> wl;               // witness -> local index
  ll best = INF; vector<int> best_choice; vector<ll> best_wc; vector<unordered_map<int,int>> best_wz;
  ll nodes = 0, prices = 0, budget = 0; bool aborted = false;
  WideBB(Solver& s) : S(s) {}
  ll price(int k, const unordered_set<int>& Tk, unordered_map<int,int>& z, vector<int>& cv) {
    prices++;
    ll c = G[k]->price(Tk, z);
    cv.clear();
    if (c < INF) for (int w : G[k]->coverage(z)) { auto it = wl.find(w); if (it != wl.end()) cv.push_back(it->second); }
    return c;
  }
  bool stale(int k, const unordered_map<int,int>& z) {   // a kept edge absent in z
    for (int e : G[k]->keep) { auto it = z.find(e); int v = it == z.end() ? S.I.z0[e] : it->second; if (v == 0) return true; }
    return false;
  }
  ll min_allowed(int i) { ll m = INF; for (size_t p = 0; p < cost[i].size(); p++) if (!forb[i][p]) m = min(m, cost[i][p]); return m; }
  void assign(int i, int p, int d) { for (int w : cov[i][p]) covcnt[w] += d; }
  void wassign(int k, int d) { for (int w : wcv[k]) wcovcnt[w] += d; }
  bool open(int w) { return !covcnt[w] && !wcovcnt[w]; }
  int nopts(int w, int& kw) {
    int km = 0; kw = 0;
    for (auto& [i, p] : mopts[w]) if (chosen[i] < 0 && !forb[i][p]) km++;
    for (auto& [k, e] : wopts[w]) if (!G[k]->keep.count(e) && !T[k].count(e)) kw++;
    return km + kw;
  }
  ll bound(ll base) {
    ll lb = base;
    for (int k = 0; k < KG; k++) lb += wc[k];
    vector<ll> mins(MG);
    for (int i = 0; i < MG; i++) if (chosen[i] < 0) { mins[i] = min_allowed(i); if (mins[i] >= INF) return INF; lb += mins[i]; }
    // dual ascent over open witnesses that only plans of menu groups can cover
    vector<pair<int,int>> order;
    for (int w = 0; w < W; w++) if (open(w)) {
      int kw, k = nopts(w, kw);
      if (k == 0) return INF;
      if (kw == 0) order.push_back({k, w});
    }
    sort(order.begin(), order.end());
    unordered_map<ll, ll> used;
    for (auto& [k, w] : order) {
      ll y = INF;
      for (auto& [i, p] : mopts[w]) {
        if (chosen[i] >= 0 || forb[i][p]) continue;
        y = min(y, cost[i][p] - mins[i] - used[((ll)i << 32) | p]);
      }
      if (y <= 0) continue;
      lb += y;
      for (auto& [i, p] : mopts[w]) if (chosen[i] < 0 && !forb[i][p]) used[((ll)i << 32) | p] += y;
    }
    return lb;
  }
  void dfs(ll base) {
    if (aborted) return;
    if (++nodes + prices > budget) { aborted = true; return; }
    S.tick();
    if (bound(base) >= best) return;
    int bw = -1, bk = INT_MAX;
    for (int w = 0; w < W; w++) if (open(w)) { int kw, k = nopts(w, kw); if (k < bk) { bk = k; bw = w; } }
    if (bw < 0) {          // all covered: menu groups left open take their cheapest allowed plan
      ll tot = base; vector<int> ch = chosen;
      for (int k = 0; k < KG; k++) tot += wc[k];
      for (int i = 0; i < MG; i++) if (ch[i] < 0) {
        ll m = INF; int mp = -1;
        for (size_t p = 0; p < cost[i].size(); p++) if (!forb[i][p] && cost[i][p] < m) { m = cost[i][p]; mp = p; }
        tot += m; ch[i] = mp;
      }
      if (tot < best) { best = tot; best_choice = ch; best_wc = wc; best_wz = wz; }
      return;
    }
    // options: (cost increase, kind, a, b); wide options priced now
    struct Choice { ll d; int kind, a, b; ll c; unordered_map<int,int> z; vector<int> cv; };
    vector<Choice> cand;
    vector<pair<int,int>> kept, forbidden;
    for (auto& [i, p] : mopts[bw]) if (chosen[i] < 0 && !forb[i][p]) cand.push_back({cost[i][p], 0, i, p, 0, {}, {}});
    for (auto& [k, e] : wopts[bw]) {
      if (G[k]->keep.count(e) || T[k].count(e)) continue;
      if (aborted || nodes + prices >= budget) { aborted = true; break; }
      Choice o{0, 1, k, e, 0, {}, {}};
      unordered_set<int> Tn = T[k]; Tn.insert(e);
      o.c = price(k, Tn, o.z, o.cv);
      if (o.c >= INF) { G[k]->keep.insert(e); kept.push_back({k, e}); continue; }   // e cannot be removed here
      o.d = o.c - wc[k];
      cand.push_back(move(o));
    }
    if (!aborted) {
      stable_sort(cand.begin(), cand.end(), [](const Choice& x, const Choice& y) { return x.d < y.d; });
      for (auto& o : cand) {
        if (o.kind == 0) {
          int i = o.a, p = o.b;
          if (!forb[i][p]) { chosen[i] = p; assign(i, p, +1); dfs(base + cost[i][p]); assign(i, p, -1); chosen[i] = -1; }
          if (!forb[i][p]) { forb[i][p] = 1; forbidden.push_back({i, p}); }
        } else {
          int k = o.a, e = o.b;
          if (G[k]->keep.count(e)) continue;
          unordered_set<int> Tn = T[k]; Tn.insert(e);
          if (stale(k, o.z)) {                  // a sibling kept an edge this solution removes
            if (nodes + prices >= budget) { aborted = true; break; }
            o.c = price(k, Tn, o.z, o.cv);
          }
          if (o.c < INF) {
            wassign(k, -1);
            auto oT = move(T[k]); ll oc = wc[k]; auto oz = move(wz[k]); auto ocv = move(wcv[k]);
            T[k] = move(Tn); wc[k] = o.c; wz[k] = o.z; wcv[k] = o.cv;
            wassign(k, +1);
            dfs(base);
            wassign(k, -1);
            T[k] = move(oT); wc[k] = oc; wz[k] = move(oz); wcv[k] = move(ocv);
            wassign(k, +1);
          }
          G[k]->keep.insert(e); kept.push_back({k, e});
        }
        if (aborted) break;
      }
    }
    for (auto& [i, p] : forbidden) forb[i][p] = 0;
    for (auto& [k, e] : kept) G[k]->keep.erase(e);
  }
};

void Solver::wide_selection(vector<vector<Plan>>& menus, vector<vector<int>>& phys, vector<unique_ptr<Group>>& wideG) {
  int nW = R.size(), nM = menus.size(), nP = phys.size();
  vector<vector<int>> wg(nW);
  for (int gi = 0; gi < nM; gi++) {
    set<int> ws; for (auto& p : menus[gi]) for (int w : p.cov) ws.insert(w);
    for (int w : ws) wg[w].push_back(gi);
  }
  for (int pi = 0; pi < nP; pi++) {
    set<int> ws;
    for (int e : phys[pi]) { auto it = Iinc.find(e); if (it != Iinc.end()) for (int w : it->second) ws.insert(w); }
    for (int w : ws) wg[w].push_back(nM + pi);
  }
  for (int w = 0; w < nW; w++) if (wg[w].empty()) return;   // infeasible: plan selection reports it
  int NG = nM + nP;
  vector<int> par(NG); for (int i = 0; i < NG; i++) par[i] = i;
  function<int(int)> fd = [&](int x) { while (par[x] != x) { par[x] = par[par[x]]; x = par[x]; } return x; };
  for (int w = 0; w < nW; w++) for (size_t j = 1; j < wg[w].size(); j++) { int a = fd(wg[w][0]), b = fd(wg[w][j]); if (a != b) par[a] = b; }
  map<int, pair<vector<int>, vector<int>>> comps;
  for (int i = 0; i < NG; i++) comps[fd(i)].first.push_back(i);
  for (int w = 0; w < nW; w++) comps[fd(wg[w][0])].second.push_back(w);
  vector<char> solved(nP, 0);
  vector<vector<Plan>> added;
  for (auto& [r, cw] : comps) {
    auto& gs = cw.first; auto& ws = cw.second;
    if (ws.empty()) continue;
    bool any = false, ok = true; ll wedges = 0;
    for (int g : gs) if (g >= nM) { if (wideG[g - nM]) { any = true; wedges += phys[g - nM].size(); } else ok = false; }
    if (!any || !ok || wedges < o.wide_min) continue;
    tick();
    WideBB B(*this);
    B.budget = o.wide_bb; B.W = ws.size();
    for (int k = 0; k < (int)ws.size(); k++) B.wl[ws[k]] = k;
    vector<int> mg, kg;
    for (int g : gs) (g < nM ? mg : kg).push_back(g);
    B.MG = mg.size(); B.KG = kg.size();
    B.cost.resize(B.MG); B.cov.resize(B.MG); B.forb.resize(B.MG); B.chosen.assign(B.MG, -1);
    B.mopts.assign(B.W, {}); B.wopts.assign(B.W, {}); B.covcnt.assign(B.W, 0); B.wcovcnt.assign(B.W, 0);
    for (int i = 0; i < B.MG; i++) {
      auto& m = menus[mg[i]];
      for (size_t p = 0; p < m.size(); p++) {
        B.cost[i].push_back(m[p].cost);
        vector<int> cv; for (int w : m[p].cov) { auto it = B.wl.find(w); if (it != B.wl.end()) cv.push_back(it->second); }
        for (int w : cv) B.mopts[w].push_back({i, (int)p});
        B.cov[i].push_back(cv);
      }
      B.forb[i].assign(m.size(), 0);
    }
    B.T.resize(B.KG); B.wc.assign(B.KG, 0); B.wz.resize(B.KG); B.wcv.resize(B.KG);
    bool infeasible = false;
    for (int k = 0; k < B.KG; k++) {
      Group* Gk = wideG[kg[k] - nM].get();
      Gk->keep.clear();
      B.G.push_back(Gk);
      for (int e : Gk->visible) {
        if (!(I.dom[e] & 1)) continue;          // cannot be removed
        auto it = Iinc.find(e); if (it == Iinc.end()) continue;
        for (int w : it->second) { auto jt = B.wl.find(w); if (jt != B.wl.end()) B.wopts[jt->second].push_back({k, e}); }
      }
      B.wc[k] = B.price(k, B.T[k], B.wz[k], B.wcv[k]);
      if (B.wc[k] >= INF) infeasible = true;
      else B.wassign(k, +1);
    }
    if (infeasible) throw Infeasible();
    B.dfs(0);
    st["wide_bb_nodes"] += B.nodes; st["wide_bb_prices"] += B.prices;
    for (auto* Gk : B.G) Gk->keep.clear();
    if (B.aborted) { st["wide_bb_aborted"]++; continue; }
    if (B.best >= INF) throw Infeasible();
    st["wide_bb"]++;
    for (int i = 0; i < B.MG; i++) { Plan p = menus[mg[i]][B.best_choice[i]]; menus[mg[i]] = {p}; }
    for (int k = 0; k < B.KG; k++) {
      Plan p{B.best_wc[k], B.G[k]->coverage(B.best_wz[k]), B.best_wz[k]};
      added.push_back({p});
      solved[kg[k] - nM] = 1;
    }
  }
  if (added.empty()) return;
  vector<vector<int>> rest;
  vector<unique_ptr<Group>> restG;
  for (int pi = 0; pi < nP; pi++) if (!solved[pi]) { rest.push_back(move(phys[pi])); restG.push_back(move(wideG[pi])); }
  phys.swap(rest); wideG.swap(restG);
  for (auto& m : added) menus.push_back(move(m));
}

void Solver::selection(vector<vector<Plan>>& menus, vector<vector<int>>& phys) {
  int nW = R.size(), nM = menus.size(), nP = phys.size();
  // witness -> covering groups
  vector<vector<int>> wg(nW);           // menu groups as gi, phys groups as nM + pi
  for (int gi = 0; gi < nM; gi++) {
    set<int> ws;
    for (auto& p : menus[gi]) for (int w : p.cov) ws.insert(w);
    for (int w : ws) wg[w].push_back(gi);
  }
  unordered_map<int,int> phys_of;
  for (int pi = 0; pi < nP; pi++) {
    for (int e : phys[pi]) phys_of[e] = pi;
    set<int> ws;
    for (int e : phys[pi]) { auto it = Iinc.find(e); if (it != Iinc.end()) for (int w : it->second) ws.insert(w); }
    for (int w : ws) wg[w].push_back(nM + pi);
  }
  for (int w = 0; w < nW; w++) if (wg[w].empty()) throw Infeasible();
  // components
  int G = nM + nP;
  vector<int> par(G); for (int i = 0; i < G; i++) par[i] = i;
  function<int(int)> fd = [&](int x) { while (par[x] != x) { par[x] = par[par[x]]; x = par[x]; } return x; };
  if (o.decomposition) { for (int w = 0; w < nW; w++) for (size_t j = 1; j < wg[w].size(); j++) { int a = fd(wg[w][0]), b = fd(wg[w][j]); if (a != b) par[a] = b; } }
  else for (int i = 1; i < G; i++) { int a = fd(0), b = fd(i); if (a != b) par[a] = b; }
  map<int, pair<vector<int>, vector<int>>> comps;   // root -> (groups, witnesses)
  for (int i = 0; i < G; i++) comps[fd(i)].first.push_back(i);
  for (int w = 0; w < nW; w++) comps[fd(wg[w][0])].second.push_back(w);
  st["components"] = comps.size();
  vector<int> choice(nM, 0);
  vector<pair<vector<int>, vector<int>>> joint;
  for (auto& [r, cw] : comps) {
    tick();
    auto& gs = cw.first; auto& ws = cw.second;
    if (ws.empty()) continue;
    bool has_phys = false; for (int g : gs) if (g >= nM) has_phys = true;
    if (!has_phys && o.decomposition) {
      double combos = 1; for (int g : gs) combos *= menus[g].size();
      if (combos <= o.enum_limit) {
        int nw = ws.size(), words = (nw + 63) / 64;
        unordered_map<int,int> wpos; for (int k = 0; k < nw; k++) wpos[ws[k]] = k;
        vector<vector<vector<uint64_t>>> mask(gs.size());
        for (size_t k = 0; k < gs.size(); k++) for (auto& p : menus[gs[k]]) {
          vector<uint64_t> m(words, 0);
          for (int w : p.cov) { auto it = wpos.find(w); if (it != wpos.end()) m[it->second >> 6] |= 1ULL << (it->second & 63); }
          mask[k].push_back(m);
        }
        vector<int> cur(gs.size(), 0), best; ll bestc = INF;
        while (true) {
          vector<uint64_t> acc(words, 0); ll c = 0;
          for (size_t k = 0; k < gs.size(); k++) { c += menus[gs[k]][cur[k]].cost; for (int j = 0; j < words; j++) acc[j] |= mask[k][cur[k]][j]; }
          bool full = true;
          for (int j = 0; j < words; j++) { uint64_t want = (j == words - 1 && nw % 64) ? ((1ULL << (nw % 64)) - 1) : ~0ULL; if ((acc[j] & want) != want) full = false; }
          if (full && c < bestc) { bestc = c; best = cur; }
          size_t k = 0;
          while (k < gs.size() && ++cur[k] == (int)menus[gs[k]].size()) { cur[k] = 0; k++; }
          if (k == gs.size()) break;
        }
        if (best.empty()) throw Infeasible();
        for (size_t k = 0; k < gs.size(); k++) choice[gs[k]] = best[k];
        st[gs.size() == 1 ? "scanned" : "enumerated"]++;
        continue;
      }
    }
    if (!has_phys && o.decomposition && o.master_bb > 0) {
      vector<int> ch; ll nodes = 0;
      if (solve_master_bb(menus, gs, ws, o.master_bb, ch, nodes)) {
        for (size_t k = 0; k < gs.size(); k++) choice[gs[k]] = ch[k];
        st["master_bb"]++; st["master_bb_nodes"] += nodes;
        continue;
      }
      st["master_bb_aborted"]++;
    }
    joint.push_back(cw);
  }
  // ---- joint program
  Model m; ll obj_const = 0;
  unordered_map<int,int> zvar;
  vector<int> pedges;
  for (auto& cw : joint) for (int g : cw.first) if (g >= nM) for (int e : phys[g - nM]) pedges.push_back(e);
  for (int e : pedges) {
    double lo = (I.dom[e] & 1) ? 0 : 1, hi = (I.dom[e] & 2) ? 1 : 0;
    if (I.z0[e]) { obj_const += 1; zvar[e] = m.var(lo, hi, -1, 0, e, 0); }
    else zvar[e] = m.var(lo, hi, 1, 0, e, 0);
  }
  if (!pedges.empty()) {
    map<vector<int>, int> pi_of;
    // reduced support: -1 dead, -2 constant true, else variable index
    auto pi = [&](int s) -> int {
      vector<int> vs;
      for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) {
        int e = I.sup_e[j];
        if (zvar.count(e)) vs.push_back(e);
        else if (!I.z0[e]) return -1;
      }
      if (vs.empty()) return -2;
      if (vs.size() == 1) return zvar[vs[0]];
      sort(vs.begin(), vs.end());
      auto it = pi_of.find(vs);
      if (it != pi_of.end()) return it->second;
      int p = m.var(0, 1, 0, 2, 0, 0);
      for (int e : vs) m.row({{p, 1}, {zvar[e], -1}}, -HINF, 0);
      vector<pair<int,double>> co{{p, 1}};
      for (int e : vs) co.push_back({zvar[e], -1});
      m.row(co, 1.0 - vs.size(), HINF);
      pi_of[vs] = p;
      return p;
    };
    set<int> touched, rows;
    for (int e : pedges) for (int j = I.e_cp[e]; j < I.e_cp[e + 1]; j++) { int c = I.e_c[j]; if (c < I.A) touched.insert(c); }
    for (int a : touched) { rows.insert(I.orow[a]); rows.insert(I.trow[a]); }
    unordered_map<int,int> uvar;        // -1 const 0, -2 const 1
    auto u = [&](int a) -> int {
      auto it = uvar.find(a); if (it != uvar.end()) return it->second;
      vector<int> ts; bool one = false;
      for (int s = I.cond_sp[a]; s < I.cond_sp[a + 1]; s++) { int t = pi(s); if (t == -2) one = true; else if (t >= 0) ts.push_back(t); }
      int r;
      if (one) r = -2;
      else if (ts.empty()) r = -1;
      else if (ts.size() == 1) r = ts[0];      // u_a equals its only support
      else {
        r = m.var(0, 1, 0, 2, 0, 0);
        for (int t : ts) m.row({{r, 1}, {t, -1}}, 0, HINF);
        vector<pair<int,double>> co{{r, 1}}; for (int t : ts) co.push_back({t, -1});
        m.row(co, -HINF, 0);
      }
      uvar[a] = r; return r;
    };
    for (int rw : rows) {
      if (!rin(rw)) continue;          // dropped row of a truncated cone
      int cnst = 0; vector<pair<int,double>> co;
      for (int j = I.row_p[rw]; j < I.row_p[rw + 1]; j++) { int t = u(I.row_a[j]); if (t == -2) cnst++; else if (t >= 0) co.push_back({t, 1}); }
      double lo = I.row_isobj[rw] ? I.row_lo[rw] - cnst : -HINF, hi = I.row_hi[rw] - cnst;
      if (co.empty()) { if (cnst > I.row_hi[rw] || (I.row_isobj[rw] && cnst < I.row_lo[rw])) throw Infeasible(); continue; }
      m.row(co, lo, hi);
    }
    set<int> sc;
    for (int e : pedges) for (int j = I.e_cp[e]; j < I.e_cp[e + 1]; j++) { int c = I.e_c[j]; if (c >= I.A) sc.insert(c); }
    for (int c : sc) {
      if (!inS[c - I.A]) continue;     // outside a truncated cone
      if (I.s_req[c - I.A]) {
        vector<pair<int,double>> co; bool one = false;
        for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1]; s++) { int t = pi(s); if (t == -2) one = true; else if (t >= 0) co.push_back({t, 1}); }
        if (one) continue;
        if (co.empty()) throw Infeasible();
        m.row(co, 1, HINF);
      } else {
        for (int s = I.cond_sp[c]; s < I.cond_sp[c + 1]; s++) {
          vector<int> vs; bool dead = false;
          for (int j = I.sup_ep[s]; j < I.sup_ep[s + 1]; j++) { int e = I.sup_e[j]; if (zvar.count(e)) vs.push_back(e); else if (!I.z0[e]) { dead = true; break; } }
          if (dead) continue;
          if (vs.empty()) throw Infeasible();
          vector<pair<int,double>> co; for (int e : vs) co.push_back({zvar[e], -1});
          m.row(co, 1.0 - vs.size(), HINF);
        }
      }
    }
  }
  // Super-groups: groups of a component merged greedily (strongest
  // coupling first) into joint menus of at most merge_limit combinations.
  // A combination that leaves a witness uncovered whose covering groups
  // all lie inside the super-group can never be selected and is dropped,
  // and dominated combinations are removed; this tightens the relaxation.
  struct Combo { ll cost; vector<int> cov; vector<pair<int,int>> pick; };
  vector<vector<Combo>> table;                       // per super-group
  for (auto& cw : joint) {
    set<int> wset(cw.second.begin(), cw.second.end());
    vector<int> mg; for (int g : cw.first) if (g < nM) mg.push_back(g);
    vector<vector<Combo>> sgs; vector<set<int>> members;
    for (int g : mg) {
      vector<Combo> cs;
      for (size_t pj = 0; pj < menus[g].size(); pj++) {
        vector<int> cv; for (int w : menus[g][pj].cov) if (wset.count(w)) cv.push_back(w);
        cs.push_back({menus[g][pj].cost, cv, {{g, (int)pj}}});
      }
      sgs.push_back(cs); members.push_back({g});
    }
    if (o.merge_limit > 1 && sgs.size() > 1) {
      auto internal = [&](const set<int>& mem) {
        vector<int> out;
        for (int w : cw.second) {
          bool all = true; for (int g : wg[w]) if (!mem.count(g)) { all = false; break; }
          if (all) out.push_back(w);
        }
        return out;
      };
      set<pair<int,int>> refused;
      while (true) {
        tick();
        // coupling = number of witnesses covered by both super-groups
        map<int,int> owner;
        for (size_t i = 0; i < members.size(); i++) for (int g : members[i]) owner[g] = i;
        map<pair<int,int>, int> cnt;
        for (int w : cw.second) {
          set<int> sg; for (int g : wg[w]) sg.insert(owner[g]);
          for (int x : sg) for (int y : sg) if (x < y) cnt[{x, y}]++;
        }
        pair<int,int> best{-1, -1}; int bc = 0;
        for (auto& [pr, c] : cnt) {
          if (refused.count({*members[pr.first].begin(), *members[pr.second].begin()})) continue;
          if ((ll)sgs[pr.first].size() * sgs[pr.second].size() > (ll)o.merge_limit * 8) continue;
          if (c > bc) { bc = c; best = pr; }
        }
        if (best.first < 0) break;
        int x = best.first, y = best.second;
        set<int> mem = members[x]; mem.insert(members[y].begin(), members[y].end());
        auto inw = internal(mem);
        vector<Combo> prod;
        for (auto& p : sgs[x]) for (auto& q : sgs[y]) {
          Combo c; c.cost = p.cost + q.cost;
          set_union(p.cov.begin(), p.cov.end(), q.cov.begin(), q.cov.end(), back_inserter(c.cov));
          if (!includes(c.cov.begin(), c.cov.end(), inw.begin(), inw.end())) continue;
          c.pick = p.pick; c.pick.insert(c.pick.end(), q.pick.begin(), q.pick.end());
          prod.push_back(move(c));
        }
        sort(prod.begin(), prod.end(), [](const Combo& a, const Combo& b) { return a.cost != b.cost ? a.cost < b.cost : a.cov.size() > b.cov.size(); });
        vector<Combo> kept;
        for (auto& c : prod) {
          bool dom = false;
          for (auto& k : kept) if (k.cost <= c.cost && includes(k.cov.begin(), k.cov.end(), c.cov.begin(), c.cov.end())) { dom = true; break; }
          if (!dom) kept.push_back(move(c));
        }
        if (kept.empty()) throw Infeasible();
        if ((int)kept.size() > o.merge_limit) { refused.insert({*members[x].begin(), *members[y].begin()}); continue; }
        sgs[x] = move(kept); members[x] = mem;
        sgs.erase(sgs.begin() + y); members.erase(members.begin() + y);
        st["merges"]++;
      }
    }
    for (auto& sg : sgs) table.push_back(sg);
  }
  // y variables per super-group combination
  int tix = 0;
  unordered_map<int, vector<int>> cov;
  for (auto& sg : table) {
    vector<pair<int,double>> co;
    for (size_t k = 0; k < sg.size(); k++) {
      int yv = m.var(0, 1, (double)sg[k].cost, 3, tix, k); co.push_back({yv, 1});
      for (int w : sg[k].cov) cov[w].push_back(yv);
    }
    m.row(co, 1, 1);
    tix++;
  }
  for (auto& cw : joint) {
    for (int w : cw.second) {
      vector<pair<int,double>> co; for (int y : cov[w]) co.push_back({y, 1});
      int np = 0; for (int e : R[w]) { auto it = zvar.find(e); if (it != zvar.end()) { co.push_back({it->second, -1}); np++; } }
      m.row(co, 1.0 - np, HINF);
    }
  }
  st["select_blocks"] += joint.size();
  // ---- serialize: enumeration choices, combination table, then the joint model
  OUT.push_back(nM); for (int gi = 0; gi < nM; gi++) OUT.push_back(choice[gi]);
  OUT.push_back(table.size());
  for (auto& sg : table) {
    OUT.push_back(sg.size());
    for (auto& c : sg) { OUT.push_back(c.pick.size()); for (auto& [g, pj] : c.pick) { OUT.push_back(g); OUT.push_back(pj); } }
  }
  OUT.push_back(m.lb.size());
  OUT.push_back(obj_const);
  for (size_t v = 0; v < m.lb.size(); v++) { OUT.push_back((ll)m.lb[v]); OUT.push_back((ll)m.ub[v]); OUT.push_back((ll)m.cost[v]); OUT.push_back(m.vtype[v]); OUT.push_back(m.va[v]); OUT.push_back(m.vb[v]); }
  OUT.push_back(m.rlo.size());
  for (size_t r = 0; r < m.rlo.size(); r++) { OUT.push_back(m.rlo[r] <= -HINF ? LLONG_MIN / 2 : (ll)m.rlo[r]); OUT.push_back(m.rhi[r] >= HINF ? LLONG_MAX / 2 : (ll)m.rhi[r]); }
  OUT.push_back(m.idx.size());
  for (ll x : m.starts) OUT.push_back(x);
  for (int x : m.idx) OUT.push_back(x);
  for (double x : m.val) OUT.push_back((ll)x);
}

// ------------------------------------------------------------------ C ABI
static vector<ll> STATS_V;
static vector<string> STATS_K;

extern "C" {
int gf_run(int n, int A, int C, int R, int W, int K,
           const int8_t* z0, const int8_t* dom,
           const int* a_key, const int* a_obj, const int* a_tup, const int* orow, const int* trow,
           const int* cond_sp, const int* sup_ep, const int* sup_e, const int* e_cp, const int* e_c,
           const int* row_lo, const int* row_hi, const int* row_p, const int* row_a, const int* row_key, const int* row_isobj,
           const int* w_p, const int* w_e, const int* kM, const int* kS, const int* ko_p, const int* ko,
           const int* s_key, const int* s_obj, const int* s_req,
           int cone, int filtering, int coarsening, int incremental, int branch_limit, int antichain_limit,
           double time_limit, int decomposition, int enum_limit, int merge_limit, int lazy, long long master_bb, int witness_classes,
           const int8_t* wmask, long long cone_budget, int cone_mode, int cone_theta, long long wide_bb, long long wide_min) {
  WMASK = wmask;
  // A recorded alternative that would complete a witness whose other
  // edges are all fixed and present can never be activated: it is fixed
  // absent (part of the cone component, Lemma "Cone").
  vector<pair<int,int8_t>> patched;
  if (cone) {
    vector<int> blocked;
    for (int w = 0; w < W; w++) {
      int cand = -1, nfree = 0; bool ok = true;
      for (int j = w_p[w]; j < w_p[w + 1] && ok; j++) {
        int e = w_e[j];
        if (z0[e]) { if (dom[e] != 2) ok = false; }
        else if (dom[e] == 3) { if (cand < 0) { cand = e; nfree = 1; } else if (e != cand) nfree = 2; }
        else if (!(dom[e] & 2)) ok = false;        // stays absent: never present anyway
      }
      if (ok && nfree == 1) blocked.push_back(cand);
    }
    // patched in place and restored on return (no copy of all n statuses)
    for (int e : blocked) { patched.push_back({e, dom[e]}); const_cast<int8_t*>(dom)[e] = 1; }
  }
  struct Restore { vector<pair<int,int8_t>>& p; const int8_t* d;
    ~Restore() { for (auto& [e, v] : p) const_cast<int8_t*>(d)[e] = v; } } restore{patched, dom};
  In I{n, A, C, R, W, K, z0, dom, a_key, a_obj, a_tup, orow, trow, cond_sp, sup_ep, sup_e, e_cp, e_c,
       row_lo, row_hi, row_p, row_a, row_key, row_isobj, w_p, w_e, kM, kS, ko_p, ko, s_key, s_obj, s_req};
  Opt o{cone, filtering, coarsening, incremental, branch_limit, antichain_limit, time_limit, decomposition, enum_limit, merge_limit, lazy, master_bb, witness_classes,
        cone ? cone_budget : 0, cone_mode, cone_theta, wide_bb, wide_min};
  unordered_map<long long,int> ctrow; CTROW = &ctrow;
  Solver s(I, o);
  int status = 0;
  try { s.run(); }
  catch (Infeasible&) { status = 1; }
  catch (Timeout&) { status = 2; }
  catch (exception& ex) { status = 3; }
  if (status != 0) { OUT.clear(); OUT.push_back(status); }
  STATS_K.clear(); STATS_V.clear();
  for (auto& [k, v] : s.st) { STATS_K.push_back(k); STATS_V.push_back(v); }
  return status;
}
// Feasibility of z0 changed at ch_e[i] to ch_v[i] on the whole instance
// (lazy pricing: is the optimum of a truncated cone a solution?): statuses
// permitted, no enforced witness present, scope conditions as required,
// and every row that holds an association whose truth changed within its
// bounds. Returns 1 if feasible.
int gf_check(int n, int A, int C, int R, int W, int K,
             const int8_t* z0, const int8_t* dom,
             const int* a_key, const int* a_obj, const int* a_tup, const int* orow, const int* trow,
             const int* cond_sp, const int* sup_ep, const int* sup_e, const int* e_cp, const int* e_c,
             const int* row_lo, const int* row_hi, const int* row_p, const int* row_a, const int* row_key, const int* row_isobj,
             const int* w_p, const int* w_e, const int* kM, const int* kS, const int* ko_p, const int* ko,
             const int* s_key, const int* s_obj, const int* s_req,
             int nch, const int* ch_e, const int* ch_v, const int8_t* wmask) {
  unordered_map<int,int> ch;
  for (int i = 0; i < nch; i++) {
    if (!(dom[ch_e[i]] & (ch_v[i] ? 2 : 1))) return 0;
    if (ch_v[i] != z0[ch_e[i]]) ch[ch_e[i]] = ch_v[i];
  }
  auto z = [&](int e) { auto it = ch.find(e); return it == ch.end() ? (int)z0[e] : it->second; };
  auto val = [&](int c, bool now) {
    for (int s = cond_sp[c]; s < cond_sp[c + 1]; s++) {
      bool all = true;
      for (int j = sup_ep[s]; j < sup_ep[s + 1]; j++) if (!(now ? z(sup_e[j]) : z0[sup_e[j]])) { all = false; break; }
      if (all) return 1;
    }
    return 0;
  };
  for (int w = 0; w < W; w++) {
    if (wmask && !wmask[w]) continue;
    bool all = true;
    for (int j = w_p[w]; j < w_p[w + 1]; j++) if (!z(w_e[j])) { all = false; break; }
    if (all) return 0;
  }
  unordered_set<int> conds, rows;
  for (auto& [e, v] : ch) for (int j = e_cp[e]; j < e_cp[e + 1]; j++) conds.insert(e_c[j]);
  for (int c : conds) {
    int v = val(c, true);
    if (c >= A) { if (v != (s_req[c - A] ? 1 : 0)) return 0; }
    else if (v != val(c, false)) { rows.insert(orow[c]); rows.insert(trow[c]); }
  }
  for (int rw : rows) {
    int t = 0;
    for (int j = row_p[rw]; j < row_p[rw + 1]; j++) t += val(row_a[j], true);
    if (t > row_hi[rw] || (row_isobj[rw] && t < row_lo[rw])) return 0;
  }
  return 1;
}
// Fill the pool with the storage of the scratch arrays a run on an
// instance of these sizes uses (see Solver), with their pages touched:
// called once when the instance is loaded.
void gf_reserve(int n, int A, int C, int R) {
  const size_t N = n, AA = A, CC = C, RR = R, AC = AA + CC;
  // (entries, bytes per value): inE, inA, inS, fixedv, req, cs_ver, cs_val,
  // rslot, rr_lo, rr_hi, nid_, inq_, rdirty_, UF parents
  vector<pair<size_t, size_t>> arrs = {{N, 1}, {AA, 1}, {CC, 1}, {N, 1}, {AC, 1}, {AC, 4}, {AC, 1},
                                       {RR, 4}, {RR, 4}, {RR, 4}, {RR, 4}, {AC, 1}, {RR, 1}, {N, 4}};
  vector<pair<void*, size_t>> got;
  for (auto [m, b] : arrs) {
    m = max(m, (size_t)1);
    for (size_t bytes : {m * b, m * sizeof(uint32_t)}) {
      void* q = map_get(bytes); memset(q, 0, page_round(bytes)); got.push_back({q, bytes});
    }
  }
  for (auto& [q, b] : got) map_put(q, b);
}
long long gf_out_size() { return OUT.size(); }
void gf_out(long long* dst) { memcpy(dst, OUT.data(), OUT.size() * sizeof(ll)); }
int gf_nstats() { return STATS_K.size(); }
const char* gf_stat_key(int i) { return STATS_K[i].c_str(); }
long long gf_stat_val(int i) { return STATS_V[i]; }
}
