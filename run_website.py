"""Start the local PostgreSQL runtime when selected, then serve the CRM."""
import argparse
from urllib.parse import urlsplit

from backend import database

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    if database.setting('CRM_DATABASE_BACKEND', 'sqlite') == 'postgres':
        address = urlsplit(database.setting('DATABASE_URL'))
        if address.hostname in ('127.0.0.1', 'localhost') and address.port == 55432:
            from scripts import local_postgres
            local_postgres.start()
    from backend.app import main

    main(port=args.port)
