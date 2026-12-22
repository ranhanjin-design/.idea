"""Register a reviewed language/name alias for one source record, never a whole chain.

python -m scripts.add_location_alias --place-id SOURCE_ID --alias 'Another name' --source-url https://venue.example/...
"""
import argparse
from urllib.parse import urlparse
from pawplan.database.db import get_connection, SCHEMA_SQL
from pawplan.sources import source_identity


def add_alias(source_id, alias, source_url):
    if not alias.strip() or urlparse(source_url).scheme not in ('http', 'https') or not urlparse(source_url).netloc:
        raise ValueError('A non-empty alias and supporting HTTP(S) source URL are required')
    conn = get_connection()
    try:
        records = []
        for table, key, entity in [('restaurants', 'restaurant_id', 'restaurant'), ('parks', 'park_id', 'park'), ('places', 'place_id', 'place')]:
            row = conn.execute(f'SELECT * FROM {table} WHERE {key}=?', (source_id,)).fetchone()
            if row:
                records.append((entity, dict(row)))
        if len(records) != 1:
            raise ValueError('Source ID must identify exactly one existing record')
        entity, row = records[0]
        conn.executescript(SCHEMA_SQL)
        conn.execute('INSERT OR REPLACE INTO location_aliases VALUES (?,?,?,?,?)',
                     (entity, source_id, alias.strip(), source_identity(row), source_url))
        conn.commit()
    finally:
        conn.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--place-id', required=True)
    parser.add_argument('--alias', required=True)
    parser.add_argument('--source-url', required=True)
    args = parser.parse_args()
    add_alias(args.place_id, args.alias, args.source_url)
    print('Saved reviewed alias for ' + args.place_id)
