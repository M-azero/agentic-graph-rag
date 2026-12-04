#!/usr/bin/env python
"""Rewrite every stored vector with the configured embedding model.

Changing `embeddings.*` makes every stored vector unreadable: the new model puts
text somewhere else in vector space, often at another width too. Re-uploading
every document would fix it, at the price of re-reading, re-OCRing and
re-extracting all of them. This does only the part that changed: it reads the
chunks already stored, embeds their text again, and swaps the new vectors in.
The knowledge graph, the chunk boundaries and the file records stay as they are.

    python scripts/reembed.py --dry-run   # what would change, no API calls
    python scripts/reembed.py             # do it
    python scripts/reembed.py --force     # also files already marked current

Run it with the API STOPPED — DuckDB lets one process hold a file, and the API
holds every file it has served:

    docker compose stop api
    docker compose run --rm api python scripts/reembed.py
    docker compose up -d api

Safe to interrupt and re-run. Each file is swapped in one transaction after all
its new vectors are written, and carries a marker naming the model that wrote
it; a re-run skips the files already done.

Covers the `duckdb` vector provider (one file per shelf) and the community
summaries in Neo4j. The `neo4j` and `local` vector providers are not handled.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

_TABLE = "chunks"
_STAGING = "chunks_reembed"


def reembed_file(path: Path, embedder, space: str, *, force=False, batch=128, log=print) -> str:
    """Re-embed one vector file. Returns what happened: 'done', 'current' or 'empty'."""
    import duckdb

    from graphrag.storage.vector.duckdb_store import read_space, write_space

    conn = duckdb.connect(str(path))
    try:
        cur = conn.cursor()
        has_chunks = cur.execute(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = ?", [_TABLE]
        ).fetchone()[0]
        if not has_chunks:
            return "empty"
        total = cur.execute(f"SELECT count(*) FROM {_TABLE}").fetchone()[0]
        if not total:
            # An empty table still has a width — the old model's — and the
            # store refuses to open a table of the wrong width, rows or not.
            # Stamping it current would leave the shelf unusable and make every
            # re-run skip it. Nothing to keep, so drop it: the API recreates it
            # at the new width on first use. Checked before the "current"
            # shortcut so a file stamped by an older version of this script is
            # repaired too.
            cur.execute(f"DROP TABLE {_TABLE}")
            write_space(cur, space)
            return "empty"
        if read_space(cur) == space and not force:
            return "current"

        # A run interrupted mid-file leaves its staging table behind.
        cur.execute(f"DROP TABLE IF EXISTS {_STAGING}")
        dim = None
        written = 0
        while written < total:
            rows = cur.execute(
                f"SELECT id, source, text, metadata FROM {_TABLE} "
                "ORDER BY id LIMIT ? OFFSET ?",
                [batch, written],
            ).fetchall()
            if not rows:
                break
            # A blank chunk never reaches the store, but an embedding API
            # rejects an empty string outright, so do not bet a file on it.
            vectors = embedder.embed_documents([(r[2] or " ") for r in rows])
            if len(vectors) != len(rows):
                raise RuntimeError(f"{len(vectors)} vectors for {len(rows)} chunks")
            if dim is None:
                dim = len(vectors[0])
                cur.execute(
                    f"CREATE TABLE {_STAGING} (id TEXT PRIMARY KEY, source TEXT, "
                    f"text TEXT, metadata TEXT, embedding FLOAT[{dim}])"
                )
            cur.executemany(
                f"INSERT INTO {_STAGING} VALUES (?, ?, ?, ?, ?)",
                [
                    (cid, src, text, meta, [float(x) for x in vec])
                    for (cid, src, text, meta), vec in zip(rows, vectors, strict=True)
                ],
            )
            written += len(rows)
            log(f"    {written}/{total} chunks")

        # The swap. Until this commits the old table is untouched, so a failure
        # anywhere above leaves the file exactly as it was.
        cur.execute("BEGIN TRANSACTION")
        try:
            cur.execute(f"DROP TABLE {_TABLE}")
            cur.execute(f"ALTER TABLE {_STAGING} RENAME TO {_TABLE}")
            cur.execute(f"CREATE INDEX IF NOT EXISTS chunks_source ON {_TABLE} (source)")
            write_space(cur, space)
            cur.execute("COMMIT")
        except Exception:
            cur.execute("ROLLBACK")
            raise
        return "done"
    finally:
        conn.close()


def reembed_communities(driver, database: str, embedder, *, batch=64) -> int:
    """Re-embed the community summaries in one Neo4j database. Returns how many."""
    with driver.session(database=database) as session:
        rows = [
            dict(r) for r in session.run(
                "MATCH (co:Community) WHERE co.summary IS NOT NULL "
                "RETURN elementId(co) AS id, co.summary AS summary"
            )
        ]
        for i in range(0, len(rows), batch):
            part = rows[i : i + batch]
            vectors = embedder.embed_documents([r["summary"] for r in part])
            session.run(
                "UNWIND $rows AS row MATCH (co:Community) WHERE elementId(co) = row.id "
                "SET co.embedding = row.embedding",
                rows=[
                    {"id": r["id"], "embedding": [float(x) for x in v]}
                    for r, v in zip(part, vectors, strict=True)
                ],
            )
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="list, change nothing")
    parser.add_argument("--force", action="store_true", help="redo files marked current")
    parser.add_argument("--skip-communities", action="store_true")
    args = parser.parse_args(argv)

    from graphrag.config.loader import load_settings
    from graphrag.container import Container
    from graphrag.embeddings.base import embedding_space

    settings, secrets = load_settings()[:2]
    if settings.storage.vector.provider != "duckdb":
        print(f"vector provider is {settings.storage.vector.provider!r}; only duckdb is handled")
        return 2
    # Straight to the provider: a migration's worth of vectors pushed through
    # the Redis cache would only evict everything else from it.
    settings.embeddings.cache.enabled = False
    container = Container(settings, secrets)
    space = embedding_space(settings.embeddings)
    root = Path(settings.storage.vector.duckdb_dir)
    files = sorted(root.glob("*/*.duckdb"))
    print(f"embedding space: {space}")
    print(f"{len(files)} vector file(s) under {root}")

    if args.dry_run:
        import duckdb

        from graphrag.storage.vector.duckdb_store import read_space

        for path in files:
            try:
                conn = duckdb.connect(str(path), read_only=True)
            except Exception as exc:
                print(f"  {path.name}: cannot open ({exc}) — is the API running?")
                continue
            try:
                marker = read_space(conn.cursor())
            finally:
                conn.close()
            state = "current" if marker == space else f"stale (written by {marker or 'unknown'})"
            print(f"  {path.parent.name}/{path.name}: {state}")
        return 0

    embedder = container.embedder
    failed = 0
    started = time.perf_counter()
    for path in files:
        label = f"{path.parent.name}/{path.name}"
        print(f"  {label}")
        try:
            outcome = reembed_file(path, embedder, space, force=args.force)
        except Exception as exc:
            failed += 1
            hint = " — stop the API first" if "lock" in str(exc).lower() else ""
            print(f"    FAILED: {exc}{hint}")
            if hint:
                return 1  # every other file will be locked too
            continue
        print(f"    {outcome}")

    if not args.skip_communities:
        databases = sorted(
            {settings.storage.graph.database} | {d.name for d in root.iterdir() if d.is_dir()}
        ) if root.exists() else [settings.storage.graph.database]
        for database in databases:
            try:
                n = reembed_communities(container.driver, database, embedder)
                print(f"  communities in {database}: {n} re-embedded")
            except Exception as exc:
                failed += 1
                print(f"  communities in {database}: FAILED: {exc}")

    print(f"finished in {time.perf_counter() - started:.0f}s, {failed} failure(s)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
