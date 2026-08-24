# Storage layout benchmark, BTC 2009-01-03 to 2013-12-31

Three copies of the same ledger, differing only in how the rows sit on
disk. They exist so the performance work in the report can be re-run and
checked rather than only asserted.

The scripts live here. The copies they build, and the logs of every run,
live outside the repo because they take up a lot of space. Pick a directory for
them and use it throughout; the commands below call it `$B`:

    B=<a directory with enough free space, outside the repo>

Paths like `unsorted/logs/...` below are relative to that directory.

Every copy holds **120,127,025 rows** of identical content, and all three
answer the benchmark query with byte-identical output. Only the time
differs.

## Before any of this works

The measurements need a database that already has BTC 2009-01-03 to
2013-12-31 in it, both the raw day files and the ledger table built from
them. That is a day's work on its own, not part of this benchmark:

    .venv/bin/python -m backend.ingestion.ingest bitcoin 2009-01-03 2013-12-31
    .venv/bin/python -m backend.ledger.build bitcoin 2009-01-03 2013-12-31

`unsorted/` is a copy of that database, taken before any later years were
loaded, and everything else is built from `unsorted/`. Copy it rather
than pointing the scripts at the live one: the live database keeps
growing, and a baseline that moves is not a baseline.

    mkdir -p $B/unsorted
    cp <data dir>/blockchain.duckdb $B/unsorted/blockchain.duckdb
    ln -s <data dir>/parquet $B/unsorted/parquet
    chmod a-w $B/unsorted/blockchain.duckdb

The databases are `chmod a-w`. A run months from now has to measure the
same bytes as the run being reported, and a stray load or index build
into one of them would leave nothing to say it had happened. Queries read
them fine; unlock with `chmod u+w <file>` if a copy really has to change.

## Results

| copy | Allinvain query | build time | file size |
|---|---|---|---|
| `unsorted/` (baseline, load order) | **9m18.270s** | - | 8.2 GB |
| `indexed/` (baseline plus an index on `address_sid`) | **9m16.304s** | 8.4 min | 12.8 GB (+4.6) |
| `sorted/` (rows ordered by `address_sid`) | **0m21.409s** | 8.2 min | 7.1 GB (-1.1) |

Sorting is worth about **26x**. Indexing is worth nothing: the query
planner does not use the index, so all that 8.4 minutes and 4.6 GB buys
is a structure that never gets read. See `indexed/explain.txt`, where the
plan for an `address_sid` lookup is still `Type: Sequential Scan` with
the index present.

These come from a single run on one shared machine, against the data
described above. The logs behind them sit beside the copies rather than
in the repo, so a clone of this repository will not contain them. Take
them as a reference point, not as something to match: what should agree
is the shape of the result, not the seconds. Following Reproducing gives
you your own.

## What was measured, and in what order

The four experiments answer four different questions, and each one only
makes sense given the answer before it.

**1. Where does the time go?** `benchmark/profile_trace.py`, logged in
`unsorted/logs/profile_trace_*.log`. Of the 555s the query spends
tracing, **99.1% is `fetch_bounded_passbook`**, the call that reads an
address's history out of the ledger. Reading the raw day files is 0.9%.
The attribution algorithm itself is 0.04s across 447 calls, near enough
to free. The two functions that actually touch storage add up to 100.0%
of the traced time, which rules out any fix aimed at the code rather than
at the data.

**2. Why is that read slow?** `benchmark/pruning.py`, logged in
`unsorted/logs/pruning_*.log`. The ledger is written one day at a time,
so it is already ordered by `block_number` while `address_sid` is
scattered through it. That means one table holds both cases, and two
lookups against it isolate the single variable:

    WHERE address_sid = ?     1305.7 ms   (417 rows returned)
    WHERE block_number = ?       2.9 ms   (6140 rows returned)

**489x**, with the faster query returning fifteen times more data. The
difference is not how much is read, it is whether a row group's recorded
minimum and maximum let the scan skip it unread. The other log in that
directory is a second run: 484x.

**3. Does an index fix it?** `benchmark/build_indexed.py`. No, and not
because the index is too weak: DuckDB declines to use it at all. Its
index suits primary keys and highly selective point lookups, while a
parallel scan over compressed columns wins here. That is what makes
reordering the right answer rather than merely the one that happened to
work. An index adds a lookup structure beside data that is still
scattered; reordering changes where the data itself sits.

**4. Does reordering fix it?** `benchmark/build_sorted.py`. Yes, 26x, and
the output does not change by a single field. The sorted copy is also
1.1 GB smaller, since one address's rows sitting together compress
better.

## Reproducing

Run from the project root, with the virtualenv's Python, with `B` set to
the directory chosen above.

The five steps follow the investigation itself: see how slow the baseline
is, find out where the time goes, find out why, and only then try the two
candidate fixes. Nothing here is quick; the whole sequence is about an
hour, almost all of it waiting.

So run any of them in the background, `nohup` in front and `&` at the
end. Where the output goes differs, though. The four scripts under
`benchmark/` write their own log and print a copy, so sending the console
half to `/dev/null` loses nothing:

    nohup .venv/bin/python -m benchmark.build_sorted \
      --source $B/unsorted/blockchain.duckdb \
      --target $B/sorted/blockchain.duckdb > /dev/null 2>&1 &

`backend.engine.query` keeps no log of its own, so the shell has to catch
its output, as steps 1 and 5 do. Discard that and the run leaves nothing
behind.

**Step 1, time the query on the baseline.** `backend.engine.query` prints
its report and nothing else, so the shell supplies the timing and the log
file. This is also what produces `allinvain.json`, which step 3 reads for
its addresses. About 9 minutes:

    ( echo "started $(date -Is)"
      time DATA_DIR=$B/unsorted .venv/bin/python -m backend.engine.query \
        0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg --chain bitcoin --method fifo \
        --window-start 2011-06-13 --window-end 2011-06-15 \
        --max-in-hops 2 --max-out-hops 2 --min-amount 100000000 \
        --json $B/unsorted/allinvain.json
      echo "finished $(date -Is)" ) > $B/unsorted/allinvain.log 2>&1

**Step 2, find where those minutes go.** This reruns the same query with
timers around every call that reaches for data, so allow nine minutes
again. Both measuring scripts take the database from `DATA_DIR` and write
to the console and to `unsorted/logs/<script>_<timestamp>.log` at once, so
nothing is lost and reruns do not overwrite each other.

    DATA_DIR=$B/unsorted .venv/bin/python -m benchmark.profile_trace

**Step 3, find out why that one call is slow.** A couple of minutes:

    DATA_DIR=$B/unsorted .venv/bin/python -m benchmark.pruning

**Step 4, build the two candidate fixes.** Both scripts open their source
read only and refuse to overwrite an existing target, so remove a copy
before rebuilding it. Each writes its own timings under the copy it
builds, so into `sorted/logs/` and `indexed/logs/`.
About 8 minutes for the sort, and about 17 for the index, most of which
is copying the file.

    .venv/bin/python -m benchmark.build_sorted \
      --source $B/unsorted/blockchain.duckdb \
      --target $B/sorted/blockchain.duckdb

    .venv/bin/python -m benchmark.build_indexed \
      --source $B/unsorted/blockchain.duckdb \
      --target $B/indexed/blockchain.duckdb

**Always build from `unsorted/`, never from the working database.** The
working database keeps growing as more years are loaded; building from it
would produce a copy that no longer matches the baseline, and the
comparison would be meaningless.

**Step 5, time the same query on both, and compare.** About 10 minutes.
`sorted/` first on purpose: it finishes in seconds, so a wrong path or a
missing copy shows up straight away instead of after nine minutes.

    for V in sorted indexed; do
      ( echo "started $(date -Is)"
        time DATA_DIR=$B/$V .venv/bin/python -m backend.engine.query \
          0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg --chain bitcoin --method fifo \
          --window-start 2011-06-13 --window-end 2011-06-15 \
          --max-in-hops 2 --max-out-hops 2 --min-amount 100000000 \
          --json $B/$V/allinvain.json
        echo "finished $(date -Is)" ) > $B/$V/allinvain.log 2>&1
    done

Then check the three graphs match, since a layout change that altered a
result would be a bug and matters more than any timing:

    .venv/bin/python -c "
    import json
    g = [json.load(open('$B/' + v + '/allinvain.json'))
         for v in ('unsorted', 'indexed', 'sorted')]
    print('IDENTICAL' if g[0] == g[1] == g[2] else 'DIFFER')"

The index also needs looking at rather than only timing, since a plan
that never touches it is the finding. This is the one step wanting the
DuckDB CLI rather than the Python package:

    duckdb -readonly $B/indexed/blockchain.duckdb \
      -c "SELECT index_name, table_name, sql FROM duckdb_indexes();
          EXPLAIN SELECT * FROM ledger
           WHERE address_sid = '0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg';" \
      > $B/indexed/explain.txt 2>&1

## Notes

- The query is hard coded in `profile_trace.py`: seed
  `0_1kptdmb6p7h3ycwsyfqremkgmshqe1q3jg`, window 2011-06-13 to 06-15,
  FIFO, two hops each way, 1 BTC threshold. It is one specific case, and
  reproducing its exact numbers matters more than being able to vary it.
- The sort key is `address_sid, block_number, tx_index`. No `token_sid`:
  this data is Bitcoin only, so every row carries the same token and
  adding it would sort to the identical order. The production reorder
  will need it for Ethereum, where one address holds many tokens, but
  that is a different experiment and belongs in a different copy.
- `parquet` in each copy is a symlink to the shared raw day files. A
  query reads the ledger and those files both, so a copy is only usable
  with them beside it. They are hundreds of gigabytes and read only in
  use, so a second copy would be waste.
- `indexed/` is the expensive one to rebuild: 8.6 minutes to copy the
  file, then 8.4 minutes to build the index. `sorted/` comes back from
  `unsorted/` in 8.2 minutes.
- Each script logs into a `logs/` directory inside the copy it worked on:
  the two measuring scripts into `unsorted/logs/`, each build script into
  the copy it builds. Files are named by start time, so reruns sit side
  by side instead of overwriting.
