# EXPLAIN ANALYZE evidence

_Generated 2026-11-07 11:37 UTC - PostgreSQL 16.15 (Debian 16.15-1.pgdg13+2) on x86_64-pc-linux-gnu_

**Data:** 60,000 synthetic shipments loaded in a transaction that was rolled back. At measurement time: 60,020 shipments, 60,014 duty assessments, 120,366 audit rows. Times are the best of 3 warm runs; they depend on the machine and are comparative, not capacity figures.

## 1. Plain view vs. materialized view

| Report | Live view (ms) | Materialized (ms) | Speed-up | Live plan root | MV plan root | Live buffers (hit/read) | MV buffers (hit/read) |
|---|---:|---:|---:|---|---|---:|---:|
| Clearance time by port | 17.05 | 0.014 | 1218x | Sort | Sort | 564/0 | 1/0 |
| Duty revenue by month | 39.12 | 0.016 | 2445x | Aggregate | Sort | 1482/0 | 1/0 |
| Daily shipment volume | 58.56 | 0.182 | 322x | Subquery Scan | Index Scan | 2540/0 | 26/0 |

Refresh cost (paid once per refresh interval instead of on every request): `mv_avg_clearance_time_by_port` 41.4 ms, `mv_duty_revenue_by_month` 45.1 ms, `mv_shipment_volume_daily` 61.5 ms, `mv_inspection_outcome_summary` 13.2 ms

### Clearance time by port

Live view:
```
Sort  (cost=3089.97..3089.99 rows=8 width=54) (actual time=17.002..17.004 rows=8 loops=1)
  Sort Key: (round(avg((EXTRACT(epoch FROM (customs_shipment.cleared_at - customs_shipment.created_at)) / 86400.0)), 2)) DESC
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=564
  ->  HashAggregate  (cost=3089.73..3089.85 rows=8 width=54) (actual time=16.990..16.994 rows=8 loops=1)
        Group Key: customs_shipment.port_of_entry
        Batches: 1  Memory Usage: 24kB
        Buffers: shared hit=564
        ->  Bitmap Heap Scan on customs_shipment  (cost=135.39..2863.73 rows=15067 width=30) (actual time=0.562..5.546 rows=30052 loops=1)
              Recheck Cond: (((status)::text = 'CLEARED'::text) AND (cleared_at IS NOT NULL))
              Heap Blocks: exact=538
              Buffers: shared hit=564
              ->  Bitmap Index Scan on idx_shipment_cleared_partial  (cost=0.00..131.62 rows=15067 width=0) (actual time=0.507..0.507 rows=30052 loops=1)
                    Buffers: shared hit=26
Planning Time: 0.140 ms
Execution Time: 17.035 ms
```
Materialized view:
```
Sort  (cost=1.20..1.22 rows=8 width=29) (actual time=0.021..0.021 rows=8 loops=1)
  Sort Key: avg_clearance_days DESC
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=1
  ->  Seq Scan on mv_avg_clearance_time_by_port  (cost=0.00..1.08 rows=8 width=29) (actual time=0.004..0.004 rows=8 loops=1)
        Buffers: shared hit=1
Planning Time: 0.034 ms
Execution Time: 0.028 ms
```

### Duty revenue by month

Live view:
```
GroupAggregate  (cost=6995.19..8795.50 rows=60008 width=80) (actual time=25.617..38.286 rows=25 loops=1)
  Group Key: (date_trunc('month'::text, da.assessed_at))
  Buffers: shared hit=1482, temp read=221 written=222
  ->  Sort  (cost=6995.19..7145.22 rows=60014 width=19) (actual time=25.493..29.515 rows=60014 loops=1)
        Sort Key: (date_trunc('month'::text, da.assessed_at)) DESC
        Sort Method: external merge  Disk: 1768kB
        Buffers: shared hit=1482, temp read=221 written=222
        ->  Seq Scan on customs_dutyassessment da  (cost=0.00..2232.17 rows=60014 width=19) (actual time=0.012..14.077 rows=60014 loops=1)
              Buffers: shared hit=1482
Planning Time: 0.092 ms
Execution Time: 38.646 ms
```
Materialized view:
```
Sort  (cost=1.83..1.89 rows=25 width=27) (actual time=0.009..0.010 rows=25 loops=1)
  Sort Key: month DESC
  Sort Method: quicksort  Memory: 26kB
  Buffers: shared hit=1
  ->  Seq Scan on mv_duty_revenue_by_month  (cost=0.00..1.25 rows=25 width=27) (actual time=0.003..0.004 rows=25 loops=1)
        Buffers: shared hit=1
Planning Time: 0.024 ms
Execution Time: 0.017 ms
```

### Daily shipment volume

Live view:
```
Subquery Scan on shipment_volume_daily  (cost=16916.07..17666.32 rows=60020 width=35) (actual time=59.169..59.429 rows=1462 loops=1)
  Buffers: shared hit=2540, temp read=304 written=305
  ->  Sort  (cost=16916.07..17066.12 rows=60020 width=43) (actual time=59.167..59.227 rows=1462 loops=1)
        Sort Key: (((date_trunc('day'::text, customs_shipment.created_at)))::date) DESC
        Sort Method: quicksort  Memory: 151kB
        Buffers: shared hit=2540, temp read=304 written=305
        ->  GroupAggregate  (cost=8053.78..10304.53 rows=60020 width=43) (actual time=43.804..58.906 rows=1462 loops=1)
              Group Key: (date_trunc('day'::text, customs_shipment.created_at)), customs_shipment.direction
              Buffers: shared hit=2540, temp read=304 written=305
              ->  Sort  (cost=8053.78..8203.83 rows=60020 width=30) (actual time=43.783..49.617 rows=60020 loops=1)
                    Sort Key: (date_trunc('day'::text, customs_shipment.created_at)), customs_shipment.direction
                    Sort Method: external merge  Disk: 2432kB
                    Buffers: shared hit=2540, temp read=304 written=305
                    ->  Seq Scan on customs_shipment  (cost=0.00..3290.25 rows=60020 width=30) (actual time=0.015..19.496 rows=60020 loops=1)
                          Buffers: shared hit=2540
Planning Time: 0.175 ms
Execution Time: 59.957 ms
```
Materialized view:
```
Index Scan Backward using uq_mv_volume_day_dir on mv_shipment_volume_daily  (cost=0.28..92.90 rows=1462 width=35) (actual time=0.005..0.126 rows=1462 loops=1)
  Buffers: shared hit=26
Planning Time: 0.025 ms
Execution Time: 0.180 ms
```

## 2. Audit-log partition pruning

`customs_auditlog` has 30 partitions (monthly + default).

| Query | Execution (ms) | Partitions scanned |
|---|---:|---|
| `changed_at` within the current month | 0.43 | 1: customs_auditlog_y2026m11 |
| `record_id = '1'` (no date filter) | 8.52 | 30 |

Pruned plan:
```
Aggregate  (cost=88.64..88.66 rows=1 width=8) (actual time=0.392..0.392 rows=1 loops=1)
  Buffers: shared hit=55
  ->  Append  (cost=0.00..84.90 rows=1498 width=0) (actual time=0.006..0.327 rows=1494 loops=1)
        Buffers: shared hit=55
        Subplans Removed: 4
        ->  Seq Scan on customs_auditlog_y2026m11 customs_auditlog_1  (cost=0.00..77.41 rows=1494 width=0) (actual time=0.006..0.237 rows=1494 loops=1)
              Filter: ((changed_at >= '2026-11-01 00:00:00+00'::timestamp with time zone) AND (changed_at < '2026-12-01 00:00:00'::timestamp without time zone))
              Buffers: shared hit=55
Planning:
  Buffers: shared hit=18
Planning Time: 0.228 ms
Execution Time: 0.421 ms
```
