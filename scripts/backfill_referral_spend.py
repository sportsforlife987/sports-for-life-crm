"""Backfill the private local referral spend archive into hosted PostgreSQL."""
import argparse
import json
import os
import sys

from psycopg.conninfo import conninfo_to_dict

from backend import database, referral_spend


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Write to the explicitly configured hosted database.')
    args = parser.parse_args()
    archive = json.loads(referral_spend.ARCHIVE.read_text(encoding='utf-8'))['reports']
    if not archive or archive[0]['label'] != 'Latest by month' or any(not item['rows'] for item in archive):
        parser.error('The local referral spend archive is empty or its format changed.')
    months = sorted({row[0] for row in archive[0]['rows']}, key=referral_spend.month_key)
    print(f'Archive contains {len(archive) - 1} snapshots and monthly data for {", ".join(months)}.')
    if not args.apply:
        return 0

    url = os.environ.get('CRM_HOSTED_DATABASE_URL', '').strip()
    if not url:
        parser.error('Set CRM_HOSTED_DATABASE_URL to the hosted CRM connection through your secrets manager.')
    try:
        connection = conninfo_to_dict(url)
        host = connection.get('host', '').casefold()
        if (not host or host in {'localhost', '127.0.0.1', '::1'} or ',' in host
                or connection.get('sslmode') not in {'require', 'verify-ca', 'verify-full'}):
            parser.error('Use a single hosted PostgreSQL hostname with TLS required.')
        with database.connect(database.PostgresTarget(url, 'crm_live')) as db:
            db.execute('SELECT pg_advisory_xact_lock(1936092236, 6)')
            inserted = referral_spend.save_archive(db, archive)
        print('Hosted archive saved.' if inserted else 'Hosted archive already exists.')
    except Exception as error:
        print(f'Hosted archive backfill failed ({type(error).__name__}).', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
