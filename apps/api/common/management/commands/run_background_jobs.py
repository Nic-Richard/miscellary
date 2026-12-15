import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from billing.grants import refresh_all_complimentary
from cards.removal import finish_pending_removals, send_notice_emails

PAUSE_SECONDS = 30
COMPLIMENTARY_SECONDS = 10 * 60


class Command(BaseCommand):
    help = (
        "Finish set removals and send their emails, and start complimentary Supporter months "
        "that are due."
    )

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true")

    def handle(self, *args, **options):
        last_complimentary = None
        while True:
            due = (
                last_complimentary is None
                or time.monotonic() - last_complimentary >= COMPLIMENTARY_SECONDS
            )
            for job, name, run in (
                (self._removals, "Set removals", True),
                (self._complimentary, "Complimentary months", due),
            ):
                if not run:
                    continue
                try:
                    job()
                except Exception as error:  # noqa: BLE001 - try again on the next pass
                    if not options["watch"]:
                        raise
                    self.stderr.write(f"{name} will retry ({type(error).__name__}).")
                finally:
                    close_old_connections()
            if due:
                last_complimentary = time.monotonic()
            if not options["watch"]:
                return
            time.sleep(PAUSE_SECONDS)

    def _removals(self) -> None:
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

    def _complimentary(self) -> None:
        started, failed = refresh_all_complimentary()
        if started:
            self.stdout.write(f"Started {started} complimentary month(s).")
        if failed:
            self.stderr.write(f"{failed} complimentary grant(s) will retry.")
