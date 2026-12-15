import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from billing.grants import refresh_all_complimentary

PAUSE_SECONDS = 10 * 60


class Command(BaseCommand):
    help = "Start complimentary Supporter months that are due, with their tickets."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        while True:
            try:
                started, failed = refresh_all_complimentary()
                if started:
                    self.stdout.write(f"Started {started} complimentary month(s).")
                if failed:
                    self.stderr.write(f"{failed} complimentary grant(s) will retry.")
            except Exception as error:  # noqa: BLE001 - try again on the next pass after any failure
                if not options["watch"]:
                    raise
                self.stderr.write(f"Complimentary months will retry ({type(error).__name__}).")
            finally:
                close_old_connections()
            if not options["watch"]:
                return
            time.sleep(PAUSE_SECONDS)
