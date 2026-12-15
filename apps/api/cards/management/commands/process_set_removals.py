import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from cards.removal import finish_pending_removals, send_notice_emails


class Command(BaseCommand):
    help = "Refund removed sets' ticket packs, take back creator rewards and send the notices."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            try:
                finished, failed = finish_pending_removals()
                if finished:
                    self.stdout.write(f"Finished {finished} set removal(s).")
                if failed:
                    self.stderr.write(f"{failed} set removal(s) will retry.")
                while True:
                    sent, unsent = send_notice_emails()
                    if unsent:
                        self.stderr.write(f"{unsent} removal email(s) will retry.")
                    if not sent:
                        break
            except Exception as error:  # noqa: BLE001 - try again on the next pass after any failure
                if not options["watch"]:
                    raise
                self.stderr.write(f"Set removal worker will retry ({type(error).__name__}).")
            finally:
                close_old_connections()
            if not options["watch"]:
                return
            time.sleep(30)
