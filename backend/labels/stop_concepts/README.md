# Stop concepts

A trace ends when an address is labelled as a service or as mixing. This
folder decides which labels count.

`vendor/concepts.yaml` is GraphSense's taxonomy: every concept declares its
parent in `broader`. `derive.py` walks up from each concept and keeps the ones
that reach `service` or `mixing`, writing the result to `stop_concepts.json`.
`lookup.py` reads that JSON and answers whether a concept stops the trace.

## Third-party files

Everything under `vendor/` comes from elsewhere and is left untouched:

| File | Origin |
|---|---|
| `vendor/concepts.yaml` | graphsense-lib, copied here unmodified |
| `vendor/LICENSE.graphsense` | graphsense-lib, covering `concepts.yaml` only |

All other files in this folder are part of this project.

## Where `vendor/concepts.yaml` came from

| | |
|---|---|
| Repository | https://github.com/graphsense/graphsense-lib |
| Path | `src/graphsenselib/tagpack/db/concepts.yaml` |
| Commit | `c1fafbe2dcef54064ac6cd506c21ebf8d5e0d6a6` |
| Retrieved | 2026-08-26 |
| Size | 26,703 bytes |
| sha256 | `a0a70bdbce0c8c17bc1caf8c2f9b681a791706d208a9814dac59f17224b2b115` |
| Taxonomy version | 0.1.0, `lastmod` 2023-01-27 |
| Changed here | Nothing. Byte-for-byte upstream |
| Licence | MIT, `Copyright (c) 2022 GraphSense`, full text in `vendor/LICENSE.graphsense` |

## Updating the taxonomy

1. Download again, pinned to a commit rather than to `master`:
   ```
   curl -L -o backend/labels/stop_concepts/vendor/concepts.yaml \
     https://raw.githubusercontent.com/graphsense/graphsense-lib/<sha>/src/graphsenselib/tagpack/db/concepts.yaml
   ```
2. Update the table above: commit, date, size, `sha256sum`.
3. Rerun `python -m backend.labels.stop_concepts.derive`.
