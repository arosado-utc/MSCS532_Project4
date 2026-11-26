# Presentation Script: EmuCache, Phase 4 Final Report

Alfredo Rosado · MSCS 532, Algorithms and Data
Structures · about 15 minutes, 15 slides plus a
reference slide


## Slide 1: Title

Good morning. My name is Alfredo Rosado, and this
is the final presentation for my project,
EmuCache, a block translation cache for a dynamic
game emulator. Over the last few weeks the project
went through three phases, and today I am
consolidating all of them into the final report:
what was built, what the measurements showed, and
where the design sits now.


## Slide 2: Why Emulators Are Slow

First, the problem. An emulator like QEMU, RPCS3,
or Dolphin does not interpret every guest
instruction as it runs. It splits the guest code
into basic blocks, translates each block once, and
caches the result, so every block dispatch after
that is a cache lookup. A game's hot loop
dispatches its blocks millions of times per
minute, so the lookup, the capacity management,
and the invalidation logic are the performance-
critical path of the whole system, and a real
block cache holds thousands of blocks, as Bellard
describes for QEMU. This project implements and
measures the three data structures that make that
caching work.


## Slide 3: Four Phases, One Machine

The project ran in four phases. Phase 1 designed
and implemented the three structures: an open-
addressing hash table, an LRU cache, and a page-
granularity self-modifying code watcher, with a
runnable demo and a test suite checked against a
reference interpreter. Phase 2 was the proof of
concept: parameterized guest workloads and sweeps
over cache size and input mix, which gave me the
baseline numbers the rest of the project is
measured against. Phase 3 optimized the two
structures the sweeps measured as weak, with a
history-based cache and an interval watcher. Today
is Phase 4, the consolidated final report and this
presentation. The guest machine is deliberately
tiny: sixteen-bit registers, a three-byte
instruction set, and 256 bytes of memory, because
the data structures are the deliverable and the
machine exists to exercise them.


## Slide 4: Every Dispatch Is a Cache Lookup

Here is the dispatch loop that everything hangs
off of. Every fetch asks the cache for the
translated block at the current program counter. A
hit runs the cached block. A miss decodes the
basic block, registers it with the watcher, and
caches it. That single loop is where all three
structures meet: the hash table answers the
lookup, the LRU list decides what to evict, and
the watcher decides what to invalidate. The
statistics counters on this loop are what make the
data structures observable.


## Slide 5: Open-Addressing Hash Table

The first structure is the hash table. It maps a
guest program counter to its translated block. I
chose open addressing over chaining because the
keys are small consecutive integers, the table
lives in a couple of arrays, and a lookup never
follows a pointer out of the structure. That is
the same shape of structure QEMU uses for its
block table. Two implementation details are worth
noting. Deletion uses tombstones, because clearing
a slot would cut the probe chain for every key
that hashes past it. And the table rehashes at a
0.7 load factor, because linear probing degrades
quickly past that point. The keys are hashed with
Knuth's multiplicative constant, so consecutive
program counters spread across the whole table
instead of clustering.


## Slide 6: LRU Cache = Hash Table + Linked List

The second structure is the LRU cache. It composes
the hash table with a doubly linked list. The
table answers whether a block is cached and
returns its list node in constant time, and the
list orders the blocks by recency, so a hit moves
a node to the front in constant time and an
eviction pops the tail in constant time. LRU was
the right default because a game's working set is
dominated by its hot loop. Those blocks are
touched on every iteration, so they stay at the
front and survive, while cold blocks, like a menu
routine or a cutscene, fall to the tail and pay
for their own re-translation if the cache is full.


## Slide 7: Self-Modifying Code Watcher

The third structure is the self-modifying code
watcher. Real console games write to their own
code at runtime: level patches, demos that rewrite
their main loop, cheat devices. A cached
translation of code that has changed is stale.
This code intercepts every guest store, and if the
target is in the code region, the watcher returns
the IDs of the blocks on that page and each one is
evicted, so the next dispatch retranslates the
patched code. The demo includes a self-patching
guest whose final score only comes out right if
invalidation works, which makes the watcher a
regression test rather than just a feature. Page
granularity is a deliberate trade-off: per-byte
tracking costs linear time per write, while pages
give constant-time lookup with bounded over-
invalidation, the same idea QEMU uses.


## Slide 8: Four Workloads, One Machine

Phase 2 extended the demo to four parameterized
workloads on the same machine. The counter is a
hot loop that hits 98 percent and saturates at
capacity two. The multi-phase game visits ten
blocks once and retires them, so it misses exactly
ten times and never re-misses. The patch game
rewrites its own increment, so its working set is
created by invalidation rather than code layout.
And the hub game round-robins three routines with
seven live blocks. The hub is the graded case, and
the chart shows its cliff: under six blocks the
hit rate is near zero, because a cyclic working
set cannot be held in a smaller LRU, and at six it
jumps to 96.2 percent.


## Slide 9: Two Measured Weaknesses

The Phase 2 sweeps pointed at two weaknesses.
First, LRU is not scan-resistant. A one-shot scan,
like a level load, pushes the hot core out of the
cache, and the next core round pays the re-miss.
Second, page granularity kills neighbors. A one-
byte patch invalidates every block on the page,
including the loopback block the write never
touched. Phase 3 built one replacement for each
weakness, and each one drops in behind the same
dispatch loop, because the emulator constructor
takes an optional cache and watcher.


## Slide 10: HistoryCache: 2Q Without the Ghost Queue

The first replacement is the history cache, the 2Q
structure of Johnson and Shasha without the ghost
queue. New blocks land in a FIFO quarantine, the
in-queue, which holds half the capacity. A second
reference promotes them to the LRU-ordered main
region, the other half. Eviction takes the head of
the quarantine first, so a one-shot scan displaces
other scan blocks before it can reach the resident
core. The split is 50-50 rather than 2Q's 25-75
because the hot cores in these workloads are four
to six blocks, and a quarter-sized quarantine
thrashes them. On the mixed scan at capacity 8 the
result is 56 misses instead of LRU's 64.


## Slide 11: IntervalWatcher: Exact Invalidation

The second replacement is the interval watcher.
Instead of pages, each block registers its exact
half-open address range. A write uses binary
search to find the window of ranges that start at
or below the written address and keeps the ones
that end above it, so the invalidation set is
exactly the blocks the write touches, with no
collateral evictions. The cost is the lookup:
order log n plus the window size, instead of the
page watcher's constant time. At a dozen cached
blocks that is a handful of comparisons, and on
the patch storm it halves the invalidation count.


## Slide 12: Four Headline Results

Here are the four headline results. Top left, the
capacity sweep on the mixed scan: the history
cache wins the middle range, 45.63 percent from
capacity 8 against 37.86 for LRU, and LRU only
overtakes it at capacity 24, where it finally
holds all 23 distinct blocks. That crossover is
the honest read of the sweep. Top right, the patch
storm: at 20 cycles the interval watcher
invalidates 19 blocks where the page watcher
invalidates 39, cutting the count in half. Bottom
left, the level chain: fetches grow by exactly 34
per level for both caches, so the optimization
changes how many fetches miss, not how the machine
scales. Bottom right, the hub cliff from Phase 2,
the working-set behavior that motivated the
history cache.


## Slide 13: Bigger Working Set, Pinned Numbers

On scaling: Phase 3 widened the code region to
0x00 through 0x80 and moved the data cells to 0x90
and up, so the working set grows to 23 distinct
blocks in one program, and the old workloads still
run unchanged. On testing: the suite grew from 19
tests in Phase 1, to 29 in Phase 2, to 40 in Phase
3. Every run is checked against a naive single-
step reference interpreter, so a bug in the cached
path fails a test rather than a demo. The edge
cases are covered: capacity 1 retranslates every
fetch, out-of-range builder parameters raise an
error, a non-halting guest hits the step limit,
and a store into the data region never touches the
cache.


## Slide 14: Limitations and Next Steps

The limitations are the accepted trade-offs. The
history cache reorders Python lists, so its
operations are linear instead of constant, and it
has no ghost queue. The interval watcher's scan
grows with the number of overlapping blocks, and
the machine is still 256 bytes. The next steps, in
order of effort, are an ARC-style adaptive split
that tunes the quarantine size online, as Megiddo
and Modha describe; adding the ghost entries back;
cuckoo hashing if worst-case probe counts ever
matter; and a C implementation of the same
structures. Further out, recent work by Liu and
colleagues translates binaries statically with an
LLM, but it cannot follow code that changes at
runtime, so a hybrid that translates stable code
ahead of time and caches the rest dynamically is
the longer direction.


## Slide 15: Three Structures, Measured Trade-offs

To close: the dispatch path is three data
structures, a hash table for lookup, a recency
list for eviction, and a watcher for invalidation.
Each one is a measured trade-off, and the Phase 3
optimizations hit exactly the weaknesses the Phase
2 sweeps measured: eight saved hits per 103
fetches, and half the invalidations. The full
project, the sweeps, the plots, and the 40-test
suite are in the repository. Thank you, and I am
happy to take questions.


## Slide 16: References

Use to talk more about the project if my
presentation is too short.


## Appendix: Corrected reference list for the report (APA 7)

Bala, V., Duesterwald, E., & Banerjia, S. (2000).
Dynamo: A transparent dynamic optimization system.
In Proceedings of the ACM SIGPLAN 2000 Conference
on Programming Language Design and Implementation
(PLDI '00) (pp. 1–12). ACM.
https://doi.org/10.1145/349299.349303

Bellard, F. (2005). QEMU, a fast and portable
dynamic translator. In Proceedings of the USENIX
Annual Technical Conference, FREENIX Track (pp.
41–46). USENIX Association.

Johnson, T., & Shasha, D. (1994). 2Q: A low
overhead high performance buffer management
replacement algorithm. In Proceedings of the 20th
International Conference on Very Large Data Bases
(VLDB '94) (pp. 439–450). Morgan Kaufmann.

Knuth, D. E. (1998). The art of computer
programming: Vol. 3. Sorting and searching (2nd
ed.). Addison-Wesley.

Liu, Z., Wang, H., Wong, W. K., Wu, D., & Wang, S.
(2026). No more translation at runtime: LLM-
empowered static binary translation. In
Proceedings of the 21st European Conference on
Computer Systems (EuroSys '26) (pp. 1023–1040).
ACM. https://doi.org/10.1145/3767295.3803600

Luk, C.-K., Cohn, R., Muth, R., Patil, H.,
Klauser, A., Lowney, P. G., Wallace, S., Reddi, V.
J., & Hazelwood, K. M. (2005). Pin: Building
customized program analysis tools with dynamic
instrumentation. In Proceedings of the 2005 ACM
SIGPLAN Conference on Programming Language Design
and Implementation (PLDI '05) (pp. 190–200). ACM.
https://doi.org/10.1145/1065010.1065034

Megiddo, N., & Modha, D. S. (2003). ARC: A self-
tuning, low overhead replacement cache. In
Proceedings of the 2nd USENIX Conference on File
and Storage Technologies (FAST '03) (pp. 115–130).
USENIX Association.

O'Neil, E. J., O'Neil, P. E., & Weikum, G. (1993).
The LRU-K page replacement algorithm for database
disk buffering. In Proceedings of the 1993 ACM
SIGMOD International Conference on Management of
Data (pp. 297–306). ACM.
https://doi.org/10.1145/170035.170081

Pagh, R., & Rodler, F. F. (2001). Cuckoo hashing.
In F. Meyer auf der Heide (Ed.), Algorithms — ESA
2001 (Lecture Notes in Computer Science, Vol.
2161, pp. 121–133). Springer.
https://doi.org/10.1007/3-540-44676-1_10
