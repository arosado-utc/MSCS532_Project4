# EmuCache: A Block Translation Cache for Dynamic Game Emulation - Final Report

**Alfredo Rosado**
University of the Cumberlands
MSCS 532 - Algorithms and Data Structures
Dr. Michael Solomon
November 29, 2026

## Introduction

This project builds the data structures behind a dynamic
game emulator's block translation cache, the subsystem that
makes emulators like QEMU, RPCS3, and Dolphin fast enough to
be usable. An emulator does not interpret every guest
instruction as it runs. It splits the guest code into basic
blocks, translates each block once, and caches the result, so
every block dispatch afterward is a cache lookup. A game's
hot loop dispatches its blocks millions of times per minute,
so the lookup, the capacity management, and the invalidation
logic are the performance-critical path, and a real block
cache holds thousands of blocks (Bellard, 2005).

This final report integrates the three phases of the
project. Phase 1 designed and implemented the three data
structures: an open-addressing hash table that maps a guest
program counter to its translated block, an LRU cache built
from the table plus a doubly linked list, and a
page-granularity watcher that invalidates cached blocks when
the guest writes to its own code. Phase 2 extended the
design to parameterized guest workloads and measured the
cache as a function of cache size and input mix, and its
sweeps identified the two weaknesses the project optimized.
Phase 3 replaced those two structures with designs built for
the measured weaknesses, a history-based cache in the 2Q
lineage and an interval-granularity watcher, and measured
the result against the Phase 1 and 2 baselines on workloads
built to expose them. Phase 4, this report, consolidates the
phases, adds the literature context, and evaluates the final
system.

The implementation is in Python, with a runnable demo, a
40-test suite checked against a naive reference interpreter,
and the measured sweeps. It is found at
https://github.com/arosado-utc/MSCS532_Project4.

## Literature Review

**Dynamic translation and code caches.** Block translation
caching is the standard design of dynamic binary
translators. QEMU translates guest code into host code in
basic blocks and keeps the translations in a cache keyed on
the guest address, and its handling of self-modifying code
watches for writes to code pages and flushes the affected
blocks (Bellard, 2005). Dynamo takes the same pattern from
the optimization side: it interprets a running native
program, selects the hot traces, optimizes them into a
software code cache, and dispatches through that cache,
which is how it speeds up binaries a static compiler already
optimized (Bala, Duesterwald, & Banerjia, 2000). Pin is the
instrumentation variant: a JIT-based dynamic translator that
caches translated fragments so instrumentation tools can run
at near-native speed (Luk et al., 2005). All three systems
share the structure this project implements: a translation
cache keyed on program counter, a bounded policy, and an
invalidation path for code that changes. EmuCache studies
that structure on a small, inspectable machine so each of
the three parts can be measured separately.

**Replacement policies.** The eviction question is the same
one the buffer manager asks. LRU is the default and the
strongest simple baseline for a workload dominated by a hot
core. History-based policies remember how many times an
object was referenced, not just when: LRU-K evicts the block
whose Kth most recent reference is oldest, at the cost of a
K-reference history per block (O'Neil, O'Neil, & Weikum,
1993). 2Q is the low-overhead approximation of that idea: a
FIFO quarantine for first references, a main region for
promoted blocks, and eviction from the quarantine first
(Johnson & Shasha, 1994). ARC makes the split adaptive,
tuning the two regions online against the measured workload
(Megiddo & Modha, 2003). The history cache implemented in
Phase 3 is 2Q without the ghost queue, and the ARC-style
adaptive split is the next step this report identifies.

**Hashing.** The lookup table needs a hash function that is
cheap and that spreads the keys it actually gets. Knuth's
multiplicative method multiplies the key by the golden-ratio
constant and keeps the high bits of the product, so
consecutive keys land far apart, and it costs one multiply
(Knuth, 1998). Cuckoo hashing is the other end of the design
space: two tables, two candidate slots per key, and a
constant number of probes in the worst case for a lookup, at
the cost of a more expensive insertion (Pagh & Rodler,
2002). For a block table keyed on consecutive program
counters the multiplicative hash is the right cost, and
cuckoo hashing is the candidate if the worst-case probe
count ever matters.

**Static translation.** Recent work attacks the problem from
the other direction, translating the entire binary statically
before it runs, with an LLM producing the translated code
(Liu et al., 2026). That removes the runtime lookup
entirely, but it must translate the whole image up front and
it cannot follow code that changes at runtime. For an
emulator that has to run self-modifying games the dynamic
cache remains necessary, and the static approach reads as a
complement to it: translate what is stable, cache what is
not.

## Design and Implementation

The guest machine is deliberately small: 16-bit registers,
a 3-byte instruction set (LOAD, STORE, ADD, SUB, JMP, JZ,
HALT), and 256 bytes of memory, of which the low 64 bytes
were code in Phases 1 and 2 and the low 128 are code in
Phase 3. A basic block starts at a program counter and ends
at, including, the first instruction that transfers control
- a jump, a conditional jump, or a halt. The machine exists
to exercise the data structures, and the translation step
is a decode into instruction records, which isolates the
caching and invalidation structures this project is about.

The first structure is the open-addressing hash table. Keys
are guest program counters: small, consecutive integers.
Open addressing was chosen over chaining because the table
lives in a couple of arrays, a probe sequence stays inside
the table, and a lookup never follows a pointer out of the
structure, the same shape of structure QEMU uses for its
block table (Bellard, 2005). The table uses linear probing
with tombstone deletion, rehashes at a 0.7 load factor, and
hashes keys with Knuth's multiplicative constant so
consecutive program counters spread across the whole table
instead of clustering (Knuth, 1998).

The second structure is the LRU cache. It composes the hash
table with a doubly linked list: the table answers whether a
block is cached and returns its list node in O(1), and the
list orders the blocks by recency so a hit moves a node to
the front in O(1) and an eviction pops the tail in O(1). LRU
is the right default for a game whose working set is
dominated by its hot loop. The blocks for that loop are
touched on every iteration, so they stay at the front of the
list and survive, while cold blocks - a menu routine, a
cutscene - fall to the tail and pay for their own
re-translation if the cache is full.

The third structure is the self-modifying code (SMC)
watcher. Real console games write to their own code at
runtime: level patches, demos that rewrite their main loop,
and cheat devices. A cached translation of code that has
changed is stale, so the watcher keeps a map from page
number to the set of block IDs whose code covers that page,
and a write to a page is an O(1) lookup whose blocks are
invalidated. Page granularity is a deliberate trade-off:
per-byte tracking costs O(n) per write, and pages give
constant-time lookup with bounded over-invalidation, the
same idea QEMU uses (Bellard, 2005). The dispatch loop and
the SMC path are shown below.

```python
def fetch_block(self, pc):
    block = self.cache.get(pc)      # O(1) lookup
    if block is not None:
        self.stats["hits"] += 1
        return block
    self.stats["misses"] += 1
    block = self._translate(pc)     # decode + cache on a miss
    return block
```

```python
def _store(self, addr, value):
    self.guest.mem[addr] = value % 256
    if addr < CODE_END:            # write into the code region?
        for block_id in self.watcher.on_write(addr):
            block = self._by_id.get(block_id)
            if block is not None:
                self._drop_block(block)   # evict + unregister
```

Table 1 summarizes the per-operation complexity of the
structures after Phase 3, the Phase 1 and 2 rows in the
first block and the Phase 3 replacements in the second.

**Table 1. Per-operation complexity**

| Structure | Operation | Complexity |
|---|---|---|
| Hash table (open addressing) | lookup / insert | O(1) avg |
| LRU cache | hit, insert, eviction | O(1) |
| Page watcher | code-write invalidation | O(1) + blocks touched |
| History cache (Phase 3) | lookup, eviction | O(n) |
| Interval watcher (Phase 3) | code-write invalidation | O(log n + w) |

## Proof of Concept

Phase 2 extended the design to a larger guest workload and
reported the cache statistics as a function of cache size
and input mix. The toy machine's code region was 64 bytes,
which caps how much code one program can hold, so the
workloads vary the working-set size and the access pattern
instead of the machine. Four parameterized guest programs
live in workloads.py, and Table 2 summarizes them at cache
capacity 8.

**Table 2. Workloads at cache capacity 8**

| Workload | Pattern | Distinct blocks | Fetches | Misses | Evictions | Invalidations |
|---|---|---|---|---|---|---|
| counter | hot loop | 4 | 200 | 4 | 0 | 0 |
| multi_phase | sequential phases | 10 | 299 | 10 | 2 | 0 |
| hub | round-robin | 7 | 184 | 7 | 0 | 0 |
| patch | self-modifying | 5 + retranslations | 304 | 10 | 0 | 5 |

The counter matches the Phase 1 demo at 98.00% hits. The
multi-phase game misses exactly ten times, its working-set
size. It evicts twice but never re-misses, because the
phases are sequential and a retired block is never
dispatched again, so a small cache pays for evictions but
not for re-translation. The hub misses exactly seven times,
its working-set size. It never evicts, because every block
stays live until the countdowns expire. The patch game
misses ten times and invalidates five blocks. The first SMC
write invalidates three blocks on page 0 and the second one
invalidates two, because the prologue is never re-fetched.

Figure 1 is the capacity sweep. The counter and the
multi-phase game saturate at capacity 2: after the warm-up
misses the live set fits in two blocks and no retired block
is ever re-fetched. The hub is the graded case. Its round is
a cycle of six distinct blocks, and an LRU smaller than the
cycle re-misses on almost every fetch, so the hit rate
stays near zero up to capacity 5 and jumps to 96.20% at
capacity 6. The cliff is the point: a cyclic working set
cannot be amortized by a smaller cache, while a sequential
one ignores capacity past the warm-up. This is the regime
the optimized replacement policies study (Megiddo & Modha,
2003).

*Figure 1. Hit rate versus cache capacity for the four
Phase 2 workloads.* (`plots/hit_rate_vs_capacity.png`)

The size sweep grows each workload about four times at
capacity 8. The counter's fetch count grows from 128 to 510
and the wall time from 0.087 to 0.331 ms, and the hit rate
goes from 96.88% to 99.22%, because the miss count stays at
its warm-up constant. The patch sweep holds the total work
at 300 iterations and shortens the patch period from 150 to
25, and the cost shows up in the counters: the hit rate
drops from 98.67% to 95.43% and the invalidation rate rises
from 4.98 to 37.52 per 1000 fetches. The first patch also
invalidates the prologue, which is never dispatched again,
the bounded over-invalidation the page granularity accepts.

The 29-test suite checks every workload against the naive
single-step reference interpreter and asserts the
hand-computed totals for misses, evictions, and
invalidations. The edge cases the phase asked for are all
covered: capacity 1 retranslates every fetch, out-of-range
parameters raise a ValueError, a non-halting guest raises
the step-limit error, a data-region store must not touch
the cache, and the hit rate stays monotone in the capacity.
The implementation challenges were hand-assembling the
programs on the 3-byte instruction set, where an off-by-one
layout overwrites the previous instruction's operand and the
program still runs, and the working-set accounting, where a
loopback that targets the middle of a block adds a
translated block for the tail of the block. Both were fixed
by keeping each byte table in the builder's docstring next
to the hand-computed totals and checking every builder
against the reference interpreter, so a layout error fails
a test instead of a demo.

## Optimization

Phase 3 pushed on the two spots where Phases 1 and 2 made
deliberate simplifications: the eviction policy and the SMC
granularity. Each new structure drops in behind the same
dispatch loop - the emulator constructor takes an optional
cache and watcher - and is measured against the Phase 1 and
2 baseline on workloads built to expose it.

The first optimization is the history cache. It is the 2Q
structure of Johnson and Shasha (1994) without the ghost
queue. New blocks land in a FIFO quarantine, the AIN queue,
which holds half of the capacity. A second reference then
promotes them to the AMR queue, an LRU list holding the
other half. Eviction takes the AIN head before it touches
the AMR, so a one-shot scan displaces other scan blocks
before it can reach the resident core. The split is 50/50
rather than 2Q's 25/75 because the hot cores here are four
to six blocks, and a quarter-sized quarantine thrashes them
at the small capacities. The eviction code is shown below.
The operations reorder Python lists, so they are O(n) in
the cache size instead of the LRU cache's O(1); at these
sizes the scan resistance buys back more than the
reordering costs.

```python
def _evict_one(self):
    """Evict the AIN head if AIN is not empty, else the AMR
    tail, and return the evicted (key, value) pair."""
    if self._ain:
        key = self._ain.pop(0)
    else:
        key = self._amr.pop(0)
    value = self._table.get(key)
    self._table.delete(key)
    self._seg.delete(key)
    self._size -= 1
    self.evictions += 1
    return (key, value)
```

The second optimization is the interval watcher. Instead of
pages, each block registers its exact half-open range in a
list sorted by start address, and a write bisects to the
window of ranges that start at or below the written address
and keeps the ones that end above it. The invalidation set
is then exactly the blocks the write touches, no
collateral evictions. The cost is the lookup: the page
watcher answers a write in constant time with bounded
over-invalidation, and the interval watcher pays a scan
over the candidate window, a handful of comparisons at a
dozen cached blocks.

The stress workloads in stress.py widen the code region to
0x00 through 0x80 so a program can hold a hot core plus a
long tail of one-shot blocks. Table 3 gives them with their
hand-computed totals, and every total is asserted by the
test suite.

**Table 3. Stress workloads at default parameters**

| Workload | Distinct blocks | Fetches | Final score |
|---|---|---|---|
| mixed_scan(4, 15, 3) | 23 | 103 | 72 |
| level_chain(4) | 23 | 137 | 96 |
| patch_storm(5, 20) | 6 | 206 | 780 |

Table 4 compares the two caches on the mixed scan at
capacity 8. The history cache misses 56 times where LRU
misses 64, and the eight saved misses are core blocks that
LRU re-translates after each scan and the history cache
keeps in the AMR.

**Table 4. Mixed scan, 15 stubs, 3 levels, at cache capacity 8**

| Cache | Fetches | Misses | Hit rate |
|---|---|---|---|
| LRU (Phases 1/2) | 103 | 64 | 37.86% |
| History (Phase 3) | 103 | 56 | 45.63% |

Figure 2 is the capacity sweep from 1 to 24 blocks. The
history cache sits at 0% until capacity 7, since the
four-block core will not fit in the three-slot AMR, and
then holds at 45.63% from capacity 8 and up. LRU is flat at
37.86% from capacity 4 to 16 and then jumps to 77.67% at
capacity 24, where the cache finally holds all 23 distinct
blocks. History wins the middle range where the working set
exceeds the cache, and it loses once the cache fits
everything, since a full LRU has no scans to resist. That
crossover is the honest read of the sweep.

*Figure 2. Hit rate versus cache capacity on the mixed scan:
LRU versus the history cache.* (`plots3/history_vs_lru.png`)

Figure 3 shows the level chain at capacity 8: the fetches
grow by 34 per level for both caches, from 69 to 205,
exactly linear, and the wall time follows the same slope.
Figure 4 compares the two SMC watchers on the patch storm.
Each phase applies the patch three times, but only the
first write of a burst finds the affected blocks still
registered. The interval watcher pays exactly one block per
burst, the loop body, for cycles minus 1 total. The page
watcher also kills the loopback block that sits on the same
page, and the hot loopback re-misses after every burst, for
a total of 3 plus 2 times cycles minus 2. At 20 cycles the
interval watcher invalidates 19 blocks and misses 25 times,
where the page watcher invalidates 39 and misses 44.

*Figure 3. Fetches and wall time versus level count on the
level chain at capacity 8.* (`plots3/levels_scaling.png`)

*Figure 4. Invalidations versus patch frequency for page and
interval watching at 20 reps per phase.*
(`plots3/patch_storm_invalidations.png`)

## Scaling Strategy

To scale the machine, Phase 3 uses the full 256 bytes of
memory, whereas Phases 1 and 2 used the low 64 as code,
which capped the working set at a handful of blocks. Phase
3 widens the code region to 0x00 through 0x80 and moves the
data cells to 0x90 and up. The split is a parameter on the
guest constructor, so the old workloads still run
unchanged. The mixed scan now holds a four-block hot core,
a 15-block stub chain, and the prologue, reload, and halt
blocks, 23 distinct blocks in one program. The level chain
varies the level count with the same builder, sweeping from
69 to 205 fetches, 34 per level, exactly linear, and the
test suite pins the formula.

## Testing and Validation

The test suite grew with the phases: 19 tests in Phase 1,
29 in Phase 2, and 40 in Phase 3. Table 5 says what each
phase added. Every run is checked against the naive
single-step reference interpreter, so a bug in the cached
path fails a test rather than a demo.

The interval watcher gets tests for exact containment with
the half-open edge, and the no-collateral case where two
blocks share a page and a one-byte write kills only the
block it covers. The history cache gets tests for promotion
and AIN-first eviction. The stress workloads get the
hand-computed totals of Table 3 asserted by the suite: the
scan workloads must finish with zero invalidations, the
level chain must grow by exactly 34 fetches per level, and
the patch storm must invalidate cycles minus 1 blocks under
interval watching and 3 plus 2 times cycles minus 2 under
page watching. The measured hit-rate and invalidation
totals from the benchmark harnesses are pinned by hand in
the same way, so a change in any structure that moves a
number fails the suite.

**Table 5. Test growth by phase**

| Phase | Tests | What the phase added |
|---|---|---|
| 1 | 19 | hash table probing, tombstones, rehashing, key spread; LRU eviction order, refresh, removal; page watcher registration and spanning pages; decoder; end-to-end runs against the reference interpreter |
| 2 | 29 | workload agreement with the reference interpreter, hand-counted totals, builder validation, hit-rate monotonicity, capacity-1 retranslation, step-limit and data-store edge cases |
| 3 | 40 | interval watcher exact ranges and unregistration, history cache promotion and AIN-first eviction, stress workloads against the reference interpreter, measured totals pinned by hand |

## Performance Analysis

The performance analysis compares the optimized system of
Phase 3 against the proof of concept of Phases 1 and 2 on
the same machine and the same workloads. Figure 5
consolidates the four headline results: the capacity sweep,
the level chain, the patch storm, and the Phase 2 hub cliff
that the history cache was built to resist.

*Figure 5. Consolidated results: capacity sweep, level
chain, patch storm, and the hub cliff.*
(`plots4/final_summary.png`)

On the mixed scan at capacity 8, the history cache buys 8
hits per 103 fetches over LRU, and the eight saved misses
are exactly the core blocks the scan would otherwise push
out. The capacity sweep says when the optimization pays:
from capacity 8 to 20 the working set exceeds the cache and
history leads by about 8 percentage points, and at capacity
24 plain LRU fits all 23 blocks and takes 77.67% against
45.63%. On the patch storm, the interval watcher halves the
invalidation count at every frequency, 19 against 39 at 20
cycles, because the invalidation set is the blocks the
write actually touches instead of the page they sit on. On
scaling, the fetch count is exactly linear in the workload
for both caches, 34 fetches per level, and the wall time
follows the same slope, so the optimized system does not
change how the machine scales, only how many of the fetches
are misses.

Each optimization costs something measurable, and the
trade-offs are the accepted ones. The history cache
reorders Python lists, so its operations are O(n) instead
of O(1), and it has no ghost queue, so an evicted scan
block that is re-referenced re-enters the quarantine
instead of being remembered. The interval watcher's scan is
O(log n + w) instead of the page watcher's O(1). At a dozen
cached blocks both costs are invisible, and the scaling
section of this report is what pins down where they would
start to show: the history operations grow with the cache,
the interval scan with the number of cached blocks, and the
page watcher's constant time is what a much larger machine
would reach for again.

## Final Evaluation

Both optimizations hit the weaknesses the Phase 2 sweeps
measured: 8 hits per 103 fetches on the mixed scan, and
half the invalidations on the patch storm. The design is
modular in the way the application needs, the cache and the
watcher are pluggable behind one dispatch loop, every
structure is measured against the baseline it replaces, and
the 40-test suite pins the measured numbers so a regression
fails loudly. The limitations are the accepted trade-offs:
the history cache's linear operations and missing ghost
queue, the interval watcher's worst-case scan, and a
machine that is still 256 bytes with a working set that
tops out at 23 blocks. The Python implementation trades
constant factors for clarity; a C implementation of the
same structures would run the lookup far faster, with
identical behavior - what gets evicted, what gets
invalidated, and when.

## Impact and Future Directions

The pattern this project implements is a translation
cache. It has a lookup table, a recency policy, and
an invalidation path. Each part is pluggable and each
part is measured on its own. The systems in the
literature run on the same pattern. QEMU runs on a
block cache (Bellard, 2005). Dynamo runs on a
software code cache (Bala, Duesterwald, & Banerjia,
2000). Pin runs on a fragment cache (Luk et al.,
2005).

The concrete next steps come in order of effort. An
ARC-style adaptive split would tune the quarantine
size online (Megiddo & Modha, 2003). Ghost entries
would bring back the part of 2Q this project dropped,
so an evicted block remembers its recent history.
Cuckoo hashing would take the worst case off the
program-counter table if the probe count there
matters (Pagh & Rodler, 2002). A C implementation of
the same structures would show where Python's
overhead sits. A wider code region or a real ROM
would be the bigger step. That is where the O(n)
costs of the history cache and the interval scan
start to show.

The static-translation work points at the longer
direction. A hybrid would translate the stable code
statically and cache the rest dynamically (Liu et
al., 2026). That is exactly the division this
project's measurements say is worth having.

## Repository

GitHub repository: https://github.com/arosado-utc/MSCS532_Project4

The repository holds the full implementation, the benchmark
harnesses from all four phases, the measured CSV results and
the plots, the 40-test suite, and the presentation materials
in `presentation/`.

## References

Bala, V., Duesterwald, E., & Banerjia, S. (2000). Dynamo: A
transparent dynamic optimization system. Proceedings of the
ACM SIGPLAN 2000 Conference on Programming Language Design
and Implementation (PLDI '00), 1-12.

Bellard, F. (2005). QEMU, a fast and portable dynamic
translator. Proceedings of the USENIX Annual Technical
Conference (FREENIX Track), 41-46.

Johnson, T., & Shasha, D. (1994). 2Q: A low overhead high
performance buffer management replacement algorithm.
Proceedings of the 20th International Conference on Very
Large Data Bases (VLDB '94), 439-450.

Knuth, D. E. (1998). The art of computer programming,
Volume 3: Sorting and searching (2nd ed.). Addison-Wesley.

Liu, Z., Wang, H., Wong, W. K., Wu, D., & Wang, S. (2026).
No more translation at runtime: LLM-empowered static binary
translation. Proceedings of the 21st European Conference on
Computer Systems (EuroSys '26), 1023-1040.

Luk, C., Cohn, R., Muth, R., Patil, H., Klauser, A., Lowney,
P. G., Wallace, S., Reddi, V. J., & Hazelwood, K. M. (2005).
Pin: Building customized program analysis tools with dynamic
instrumentation. Proceedings of the 26th ACM SIGPLAN
Conference on Programming Language Design and Implementation
(PLDI '05), 190-200.

Megiddo, N., & Modha, D. S. (2003). ARC: A self-tuning, low
overhead replacement cache. Proceedings of the 2nd USENIX
Conference on File and Storage Technologies (FAST '03),
115-130.

O'Neil, E. J., O'Neil, P. E., & Weikum, G. (1993). The LRU-K
page replacement algorithm for database disk buffering.
Proceedings of the 1993 ACM SIGMOD International Conference
on Management of Data, 297-306.

Pagh, R., & Rodler, F. F. (2002). Cuckoo hashing. In
Proceedings of the 9th European Symposium on Algorithms (ESA
2001) (Lecture Notes in Computer Science, Vol. 2161, pp.
121-133). Springer.
