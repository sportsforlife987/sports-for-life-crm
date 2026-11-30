from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from backend import fetch_metabase_enrollments as worker


class EnrollmentMailTests(unittest.TestCase):
    def test_uses_gmail_arrival_time_and_catches_up_after_a_gap(self):
        mail = MagicMock()
        mail.login.return_value = mail.select.return_value = ('OK', [])
        mail.uid.side_effect = [
            ('OK', [b'10']),
            ('OK', [b'1 (UID 10 INTERNALDATE "20-Nov-2026 09:00:00 +0530")']),
            ('OK', [b'11 12']),
            ('OK', [b'2 (UID 11 INTERNALDATE "24-Nov-2026 09:00:00 +0530")',
                    b'3 (UID 12 INTERNALDATE "23-Nov-2026 09:00:00 +0530")']),
            ('OK', [b'11']),
            ('OK', [b'2 (UID 11 INTERNALDATE "24-Nov-2026 09:00:00 +0530")']),
        ]
        with (
            TemporaryDirectory() as folder,
            patch.object(worker, 'STATE', Path(folder)),
            patch.object(worker, 'mailbox_settings', return_value=('gmail', 'password', 's@example.com')),
            patch.object(worker.imaplib, 'IMAP4_SSL') as imap,
            patch.object(worker, 'attachments', side_effect=[[b'first'], [b'latest'], [b'latest']]) as attachments,
            patch.object(worker.enrollments, 'import_file') as importer,
            patch.object(worker, 'datetime', wraps=datetime) as clock,
        ):
            imap.return_value.__enter__.return_value = mail
            clock.now.side_effect = [datetime(2026, 11, day, 10, tzinfo=worker.IST) for day in (20, 24, 24)]
            self.assertEqual([worker.run(), worker.run(), worker.run()], [1, 1, 0])
            self.assertEqual([call.args[1] for call in attachments.call_args_list], [b'10', b'11', b'11'])
            self.assertEqual(importer.call_args.kwargs['mail_period'], ('2026-11-20', '2026-11-24'))
            self.assertEqual(importer.call_count, 2)
