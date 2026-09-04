# Storage layout benchmark, BTC 2009-01-03 to 2013-12-31

This benchmark tests whether the physical row order of the ledger table
affects query performance. Three copies of the same BTC ledger table
(2009-01-03 to 2013-12-31) are built and timed on the same trace query:

- `unsorted/` — rows in load order (by day, as ingested)
- `indexed/` — the unsorted layout plus an index on `address_sid`
- `sorted/` — rows reordered by `address_sid, block_number, tx_index`

The copies live outside the repo. Pick a directory with enough free space
and use it throughout; the commands below call it `$B`.

    B=<a directory with enough free space>

## Building the unsorted baseline

Start from a fresh, empty database rather than pointing at the working one:

    DATA_DIR=$B/unsorted .venv/bin/python -m backend.init_db

`init_db` creates the schema for every chain, `ethereum` included; that
schema stays empty here and takes no part in this benchmark.

Copy the rows from the working database, which has to hold BTC 2009-01-03
to 2013-12-31 as `ingestion.ingest` and `ledger.build` left it, before any
`ledger.rebuild`.

    duckdb $B/unsorted/blockchain.duckdb -c "
    ATTACH '<path to the working database>' AS old (READ_ONLY);
    INSERT INTO bitcoin.ledger SELECT * FROM old.bitcoin.ledger;
    INSERT INTO loaded_partitions SELECT * FROM old.loaded_partitions
      WHERE ledger_sid = 'bitcoin-mainnet';
    "

Check the row count matches the source before trusting the copy:

    duckdb <path to the working database> -readonly -c "SELECT COUNT(*) FROM bitcoin.ledger;"
    duckdb $B/unsorted/blockchain.duckdb -readonly -c "SELECT COUNT(*) FROM bitcoin.ledger;"

A query reads the ledger and the raw day files both, so the parquet files for
BTC 2009-01-03 to 2013-12-31 must already exist. This benchmark reads the
project's own copy of them, at the `RAW_DIR/parquet` that `.env` points to.

Then lock the database read-only. Queries read it fine; unlock with
`chmod u+w <file>` if the copy genuinely has to change.

    chmod a-w $B/unsorted/blockchain.duckdb

## Timing the baseline query

`backend.engine.query` writes no log file of its own, so the shell redirects
what it prints into `allinvain.log` and supplies the timing. `--json` saves
the traced graph to `allinvain.json`, which the graphs from `indexed/` and
`sorted/` are later checked against, since all three are expected to be
identical. The query takes several minutes, so run it in the background:

    ( echo "started $(date -Is)"
      time DATA_DIR=$B/unsorted .venv/bin/python -m backend.engine.query \
        0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg --chain bitcoin --method fifo \
        --window-start 2011-06-13 --window-end 2011-06-15 \
        --max-in-hops 2 --max-out-hops 2 --min-amount 100000000 \
        --json $B/unsorted/allinvain.json
      echo "finished $(date -Is)" ) > $B/unsorted/allinvain.log 2>&1 &

Check progress with:

    cat $B/unsorted/allinvain.log
    pgrep -af "backend.engine.query"

## Where the time goes

Our baseline run took **8m1.027s** (`$B/unsorted/allinvain.log`), one
wall-clock number that says nothing about where the time went. To find the
bottleneck, `profile_trace.py` runs the same query, hard coded in the script,
with timers around every call that reaches for data. It writes its own log to
`$B/unsorted/logs/profile_trace_<timestamp>.log`.

    nohup env DATA_DIR=$B/unsorted .venv/bin/python -m benchmark.profile_trace > /dev/null 2>&1 &
    tail -f $B/unsorted/logs/profile_trace_*.log

In our run (`profile_trace_*.log`), the bottleneck is `fetch_bounded_passbook`,
the call that reads one address's history out of the ledger: **480.43s of the
483.71s trace (99.3%)**, 447 calls at about 1.07s each. `pruning.py` looks at
why that read is slow.

## Why that read is slow

DuckDB stores a table in row groups and records each column's minimum and
maximum per group, a zone map. A lookup checks those first and skips any group
whose range cannot hold the value, without reading it. How much gets skipped
therefore depends on how the rows are laid out. The ledger is written a day at
a time, so `block_number` climbs steadily and each group covers a narrow range
of it, while `address_sid` is scattered across the whole table, leaving every
group's range wide enough to hold almost any address. Nothing can be skipped,
and every lookup scans all the rows.

`pruning.py` compares the two on the same table: `WHERE address_sid = ?`, what
the engine actually does, against `WHERE block_number = ?`, what it looks like
when skipping works. Each runs with 30 different values: 30 addresses sampled
from `allinvain.json` with a fixed seed, and 30 blocks taken one every four
million rows, so no two lookups read the same row group, which would leave the
second one reading from memory. Each is timed on its own and reported as the
median and the mean so a single unlucky run cannot skew it. The first is
dropped, since it pays the one-off cost of the connection reading the table's
metadata. Same table, same columns, same shape of query: the only variable is
whether the filter column is clustered.

    DATA_DIR=$B/unsorted .venv/bin/python -m benchmark.pruning --graph $B/unsorted/allinvain.json

In our run (`pruning_*.log`), the `address_sid` lookup averaged **1133.2 ms**
and the `block_number` lookup **23.4 ms**, a difference of **48x**. A gap that
large makes it worth building two copies and timing them: one with an index on
`address_sid`, one with the rows sorted by `address_sid, block_number,
tx_index`.

## Building the two copies

`fetch_bounded_passbook`, the read that dominates, filters like this:

    WHERE address_sid = ?
      AND token_sid = COALESCE(?, token_sid)
      AND (? IS NULL OR (block_number, tx_index, pair_index) <= (?, ?, ?))
      AND (? IS NULL OR block_timestamp < ?)

The indexed copy and the sorted copy both target `address_sid`: it is the
equality filter in that read, and the column the scan cannot skip on. They
differ in what they change, an index adds a lookup structure beside rows that
stay where they are, sorting moves the rows themselves.

### The indexed copy

`build_indexed.py` copies the baseline database file as it stands, then builds an
index on `address_sid`. Every row stays in the same place on disk as in the
baseline, so the index is the only difference between the two. The copy and the
index build are timed separately, and the file size before and after says what
the index cost.

    nohup .venv/bin/python -m benchmark.build_indexed \
      --source $B/unsorted/blockchain.duckdb \
      --target $B/indexed/blockchain.duckdb > /dev/null 2>&1 &

### The sorted copy

The sort key follows the rest of that filter. `address_sid` goes first, putting
one address's rows together so the zone maps can skip the rest of the table, then
`block_number, tx_index`, so the position bound narrows things further within them
and the rows arrive in the order the engine reads them. `token_sid` and
`pair_index` are left out because every row here is Bitcoin, so both are constant
and adding them would sort to the same order.

`build_sorted.py` reads the baseline in that order and writes the rows into a new
database. DuckDB has no way to reorder the rows of an existing table, so a sorted
copy has to be written out as a new one.

    nohup .venv/bin/python -m benchmark.build_sorted \
      --source $B/unsorted/blockchain.duckdb \
      --target $B/sorted/blockchain.duckdb > /dev/null 2>&1 &

Both scripts lock the copy read-only when they finish, and neither will write
over a database that already exists at `--target`, so delete the old copy before
rebuilding it.

## Timing the two copies

The same query again, once per copy, timed and logged the same way as the
baseline. Run them one after the other, not at once, so they do not compete for
the disk.

The indexed copy:

    ( echo "started $(date -Is)"
      time DATA_DIR=$B/indexed .venv/bin/python -m backend.engine.query \
        0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg --chain bitcoin --method fifo \
        --window-start 2011-06-13 --window-end 2011-06-15 \
        --max-in-hops 2 --max-out-hops 2 --min-amount 100000000 \
        --json $B/indexed/allinvain.json
      echo "finished $(date -Is)" ) > $B/indexed/allinvain.log 2>&1 &

The sorted copy:

    ( echo "started $(date -Is)"
      time DATA_DIR=$B/sorted .venv/bin/python -m backend.engine.query \
        0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg --chain bitcoin --method fifo \
        --window-start 2011-06-13 --window-end 2011-06-15 \
        --max-in-hops 2 --max-out-hops 2 --min-amount 100000000 \
        --json $B/sorted/allinvain.json
      echo "finished $(date -Is)" ) > $B/sorted/allinvain.log 2>&1 &

## Checking the three graphs match

A layout that changed the answer would be a bug. All three copies hold the same
rows, so all three should trace the same graph, field for field.

    .venv/bin/python -c "
    import json
    g = [json.load(open('$B/' + v + '/allinvain.json'))
         for v in ('unsorted', 'indexed', 'sorted')]
    print('IDENTICAL' if g[0] == g[1] == g[2] else 'DIFFER')"

`==` on the loaded graphs compares them all the way down, every node, link and
amount. Our run printed **IDENTICAL**: all three copies traced the same 533
nodes and 1478 links.

## Whether the index is used at all

    duckdb -readonly $B/indexed/blockchain.duckdb \
      -c "SELECT schema_name, table_name, index_name, sql FROM duckdb_indexes();
          EXPLAIN SELECT * FROM bitcoin.ledger
           WHERE address_sid = '0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg';" \
      > $B/indexed/explain.txt 2>&1

The first query confirms the index is there, the second prints the plan DuckDB
chose for an address lookup.

In our run (`explain.txt`) the index exists, `ledger_address` on
`bitcoin.ledger(address_sid)`, and the plan for that lookup is still `SEQ_SCAN`,
`Type: Sequential Scan`. The planner reads the whole table instead of using the
index.

## Results

All three copies ran the same query and traced the identical graph.

| copy | query | build | file size |
|---|---|---|---|
| `unsorted` (baseline) | 8m1.027s | — | 8.0 GB |
| `indexed` | 8m16.140s | 233s | 13.2 GB |
| `sorted` | 19.624s | 27s | 7.1 GB |

Sorting is the one that helps: about **24x** faster, and 0.9 GB smaller, since
one address's rows sitting together compress better. The index changes nothing,
because the planner never uses it, and costs 233s to build and 5.1 GB of space.
