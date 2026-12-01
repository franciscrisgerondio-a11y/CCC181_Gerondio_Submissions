# Performance: indexes and EXPLAIN ANALYZE

## Test data

A development database with one extra game of 3 courts, 200,000 tickets spread over 90 days and 200,000 visitors (one per ticket). Only tickets from the last hour were waiting, like a real queue where almost every ticket is history. After the test the database was rebuilt from the migrations. The scripts are `perf-data.sql` and `perf-queries.sql` in this folder.

## Indexes added (migration `add ticket indexes`)

| Index | For which query | Why this shape |
| --- | --- | --- |
| `ix_tickets_visitor_id` on `(visitor_id)` | My tickets, shown on every page | Foreign keys are not indexed automatically. The existing partial unique index only covers waiting and called rows, so it cannot serve a lookup of all of a visitor's tickets |
| `ix_tickets_court_created` on `(court_id, created_at)` | Daily summary, today by court, and the persona report | Equality column first (the court), then the date range |

No separate index was added for the waiting line of a court. The partial unique index `uq_tickets_one_active_per_court` already holds only waiting and called rows, so it stays small and the planner can use it for that query.

## Queries changed so the index can be used

An index only helps when the query can use it. The first version of the reports grouped every ticket ever made, and `(created_at AT TIME ZONE ...)::date = ...` wraps the column in a function, so an index on `created_at` could not be used. The reports now ask for a date range instead:

- Daily summary: only the last 7 days (`created_at >= start of the day 6 days ago`, Philippine time).
- Today by court: `created_at` from the start of today to the start of tomorrow.
- Persona report: only the last 14 days.

The results on the Reports page did not change in my hand check.

## Plans before the migration

### Tickets of one visitor (runs on every page)

```
                                                           QUERY PLAN                                                           
--------------------------------------------------------------------------------------------------------------------------------
 Nested Loop  (cost=4743.67..4745.08 rows=1 width=22) (actual time=9.259..12.208 rows=1 loops=1)
   Join Filter: (courts.id = tickets.court_id)
   ->  Gather Merge  (cost=4743.67..4743.78 rows=1 width=22) (actual time=9.243..12.189 rows=1 loops=1)
         Workers Planned: 1
         Workers Launched: 1
         ->  Sort  (cost=3743.66..3743.66 rows=1 width=22) (actual time=6.990..6.991 rows=0 loops=2)
               Sort Key: tickets.created_at, tickets.id
               Sort Method: quicksort  Memory: 25kB
               Worker 0:  Sort Method: quicksort  Memory: 25kB
               ->  Parallel Seq Scan on tickets  (cost=0.00..3743.65 rows=1 width=22) (actual time=6.934..6.934 rows=0 loops=2)
                     Filter: (visitor_id = 13)
                     Rows Removed by Filter: 100004
   ->  Seq Scan on courts  (cost=0.00..1.26 rows=3 width=4) (actual time=0.013..0.013 rows=1 loops=1)
         Filter: (game_id = 7)
         Rows Removed by Filter: 18
 Planning Time: 0.199 ms
 Execution Time: 12.260 ms
(17 rows)
```

### Daily summary

```
 Limit  (cost=6794.12..6794.13 rows=7 width=20) (actual time=59.348..62.126 rows=7 loops=1)
   ->  Sort  (cost=6794.12..6799.67 rows=2223 width=20) (actual time=59.346..62.123 rows=7 loops=1)
         Sort Key: (((t.created_at AT TIME ZONE 'Asia/Manila'::text))::date) DESC
         Sort Method: quicksort  Memory: 25kB
         ->  Finalize HashAggregate  (cost=6718.45..6751.80 rows=2223 width=20) (actual time=59.270..62.055 rows=7 loops=1)
               Group Key: (((t.created_at AT TIME ZONE 'Asia/Manila'::text))::date)
               Batches: 1  Memory Usage: 121kB
               ->  Gather  (cost=6558.22..6708.64 rows=1308 width=20) (actual time=59.051..62.028 rows=14 loops=1)
                     Workers Planned: 1
                     Workers Launched: 1
                     ->  Partial HashAggregate  (cost=5558.22..5577.84 rows=1308 width=20) (actual time=56.677..56.683 rows=7 loops=2)
                           Group Key: ((t.created_at AT TIME ZONE 'Asia/Manila'::text))::date
                           Batches: 1  Memory Usage: 73kB
                           Worker 0:  Batches: 1  Memory Usage: 73kB
                           ->  Hash Join  (cost=1.30..5545.14 rows=1308 width=10) (actual time=0.224..55.284 rows=7568 loops=2)
                                 Hash Cond: (t.court_id = c.id)
                                 ->  Parallel Seq Scan on tickets t  (cost=0.00..5508.42 rows=9154 width=18) (actual time=0.148..51.949 rows=7570 loops=2)
                                       Filter: (created_at >= (((((now() AT TIME ZONE 'Asia/Manila'::text))::date - 6))::timestamp without time zone AT TIME ZONE 'Asia/Manila'::text))
                                       Rows Removed by Filter: 92434
                                 ->  Hash  (cost=1.26..1.26 rows=3 width=4) (actual time=0.022..0.022 rows=3 loops=2)
                                       Buckets: 1024  Batches: 1  Memory Usage: 9kB
                                       ->  Seq Scan on courts c  (cost=0.00..1.26 rows=3 width=4) (actual time=0.016..0.017 rows=3 loops=2)
                                             Filter: (game_id = 7)
                                             Rows Removed by Filter: 18
 Planning Time: 0.772 ms
 Execution Time: 62.317 ms
(26 rows)
```

### Today by court

```
 Sort  (cost=8476.20..8476.20 rows=3 width=40) (actual time=48.734..51.506 rows=3 loops=1)
   Sort Key: (count(t.id)) DESC, c.number
   Sort Method: quicksort  Memory: 25kB
   ->  HashAggregate  (cost=8476.13..8476.17 rows=3 width=40) (actual time=48.716..51.489 rows=3 loops=1)
         Group Key: c.id
         Batches: 1  Memory Usage: 24kB
         ->  Hash Right Join  (cost=1001.30..8473.38 rows=275 width=36) (actual time=0.500..51.070 rows=1824 loops=1)
               Hash Cond: (t.court_id = c.id)
               ->  Gather  (cost=1000.00..8466.00 rows=1928 width=24) (actual time=0.270..50.634 rows=1830 loops=1)
                     Workers Planned: 1
                     Workers Launched: 1
                     ->  Parallel Seq Scan on tickets t  (cost=0.00..7273.20 rows=1134 width=24) (actual time=0.149..45.969 rows=915 loops=2)
                           Filter: ((created_at >= (today start)) AND (created_at < (tomorrow start)))
                           Rows Removed by Filter: 99089
               ->  Hash  (cost=1.26..1.26 rows=3 width=16) (actual time=0.012..0.014 rows=3 loops=1)
                     Buckets: 1024  Batches: 1  Memory Usage: 9kB
                     ->  Seq Scan on courts c  (cost=0.00..1.26 rows=3 width=16) (actual time=0.009..0.010 rows=3 loops=1)
                           Filter: ((deleted_at IS NULL) AND (game_id = 7))
                           Rows Removed by Filter: 18
 Planning Time: 0.474 ms
 Execution Time: 51.550 ms
(21 rows)
```

## Plans after the migration

### Tickets of one visitor (runs on every page)

```
 Sort  (cost=9.75..9.75 rows=1 width=22) (actual time=0.048..0.048 rows=1 loops=1)
   Sort Key: tickets.created_at, tickets.id
   Sort Method: quicksort  Memory: 25kB
   ->  Nested Loop  (cost=0.42..9.74 rows=1 width=22) (actual time=0.029..0.030 rows=1 loops=1)
         Join Filter: (courts.id = tickets.court_id)
         ->  Index Scan using ix_tickets_visitor_id on tickets  (cost=0.42..8.44 rows=1 width=22) (actual time=0.016..0.017 rows=1 loops=1)
               Index Cond: (visitor_id = 13)
         ->  Seq Scan on courts  (cost=0.00..1.26 rows=3 width=4) (actual time=0.010..0.010 rows=1 loops=1)
               Filter: (game_id = 7)
               Rows Removed by Filter: 18
 Planning Time: 0.173 ms
 Execution Time: 0.067 ms
(12 rows)
```

### Daily summary

```
 Limit  (cost=6019.88..6019.90 rows=7 width=20) (actual time=18.003..18.007 rows=7 loops=1)
   ->  Sort  (cost=6019.88..6025.35 rows=2189 width=20) (actual time=18.002..18.004 rows=7 loops=1)
         Sort Key: (((t.created_at AT TIME ZONE 'Asia/Manila'::text))::date) DESC
         Sort Method: quicksort  Memory: 25kB
         ->  HashAggregate  (cost=5945.38..5978.21 rows=2189 width=20) (actual time=17.965..17.974 rows=7 loops=1)
               Group Key: ((t.created_at AT TIME ZONE 'Asia/Manila'::text))::date
               Batches: 1  Memory Usage: 121kB
               ->  Nested Loop  (cost=98.37..5923.49 rows=2189 width=10) (actual time=0.791..15.806 rows=15135 loops=1)
                     ->  Seq Scan on courts c  (cost=0.00..1.26 rows=3 width=4) (actual time=0.006..0.011 rows=3 loops=1)
                           Filter: (game_id = 7)
                           Rows Removed by Filter: 18
                     ->  Bitmap Heap Scan on tickets t  (cost=98.37..1932.12 rows=3831 width=18) (actual time=0.739..3.393 rows=5045 loops=3)
                           Recheck Cond: ((c.id = court_id) AND (created_at >= (start of the day 6 days ago)))
                           Heap Blocks: exact=6116
                           ->  Bitmap Index Scan on ix_tickets_court_created  (cost=0.00..97.41 rows=3831 width=0) (actual time=0.504..0.504 rows=5045 loops=3)
                                 Index Cond: ((court_id = c.id) AND (created_at >= (start of the day 6 days ago)))
 Planning Time: 0.395 ms
 Execution Time: 18.186 ms
(18 rows)
```

### Today by court

```
 Sort  (cost=3061.43..3061.43 rows=3 width=40) (actual time=2.478..2.479 rows=3 loops=1)
   Sort Key: (count(t.id)) DESC, c.number
   Sort Method: quicksort  Memory: 25kB
   ->  GroupAggregate  (cost=14.27..3061.40 rows=3 width=40) (actual time=0.990..2.456 rows=3 loops=1)
         Group Key: c.id
         ->  Nested Loop Left Join  (cost=14.27..3058.81 rows=255 width=36) (actual time=0.186..2.260 rows=1824 loops=1)
               ->  Index Scan using courts_pkey on courts c  (cost=0.14..12.50 rows=3 width=16) (actual time=0.012..0.016 rows=3 loops=1)
                     Filter: ((deleted_at IS NULL) AND (game_id = 7))
                     Rows Removed by Filter: 18
               ->  Bitmap Heap Scan on tickets t  (cost=14.13..1010.98 rows=446 width=24) (actual time=0.148..0.665 rows=608 loops=3)
                     Recheck Cond: ((court_id = c.id) AND (created_at >= (today start)) AND (created_at < (tomorrow start)))
                     Heap Blocks: exact=1591
                     ->  Bitmap Index Scan on ix_tickets_court_created  (cost=0.00..14.02 rows=446 width=0) (actual time=0.081..0.081 rows=608 loops=3)
                           Index Cond: ((court_id = c.id) AND (created_at >= (today start)) AND (created_at < (tomorrow start)))
 Planning Time: 0.435 ms
 Execution Time: 2.534 ms
(16 rows)
```

(In the plans above, long date expressions in the `Filter` and `Cond` lines are shortened to words such as "today start".)

## Comparison

| Query | Before | After | Plan after |
| --- | --- | --- | --- |
| Tickets of one visitor | 12.3 ms, Parallel Seq Scan on `tickets` | 0.07 ms | Index Scan using `ix_tickets_visitor_id` |
| Daily summary | 62.3 ms, Parallel Seq Scan on `tickets` | 18.2 ms | Bitmap Index Scan on `ix_tickets_court_created` |
| Today by court | 51.6 ms, Parallel Seq Scan on `tickets` | 2.5 ms | Bitmap Index Scan on `ix_tickets_court_created` |

Before the migration, every query read all 200,000 tickets. The visitor lookup removed about 200,000 rows by filter to find one. After it, the planner jumps straight to the matching rows. The daily summary still reads about 15,000 tickets because it really needs the last 7 days of data, so it gains less than the other two. Times vary a little between runs, and the change from a Seq Scan to an index scan is what matters.

Each index costs disk space and makes every INSERT and UPDATE on `tickets` a little slower, so I added only the two that these queries use.
