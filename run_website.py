"""Start the local PostgreSQL runtime when selected, then serve the CRM."""
from urllib.parse import urlsplit

from backend import database

if __name__ == '__main__':
    if database.setting('CRM_DATABASE_BACKEND', 'sqlite') == 'postgres':
        address = urlsplit(database.setting('DATABASE_URL'))
        if address.hostname in ('127.0.0.1', 'localhost') and address.port == 55432:
            from scripts import local_postgres
            local_postgres.start()
    from backend.app import main

    main()
