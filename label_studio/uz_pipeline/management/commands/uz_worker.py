import os
import threading
import time

from django.core.management.base import BaseCommand
from django.db import connection
from uz_pipeline import pipeline
from uz_pipeline.models import Source

POLL_S = 3


class Command(BaseCommand):
    help = 'Navbatdagi ishlarni zanjirdan o‘tkazadi: --workers ta oqim, har biri bittadan ish oladi.'

    def add_arguments(self, parser):
        workers = os.environ.get('UZ_WORKERS') or pipeline.env_value('UZ_WORKERS') or 1
        parser.add_argument('--workers', type=int, default=int(workers), help='standart: UZ_WORKERS (.env)')

    def handle(self, *args, workers, **options):
        # Oldingi ishchi uzilib qolgan bo'lsa, uning ishi qayta navbatga tushadi.
        Source.objects.filter(status=Source.Status.RUNNING).update(status=Source.Status.QUEUED, stage='')
        self.stdout.write(f'Ishchi tayyor: {pipeline.root()}, {workers} oqim')
        for number in range(1, workers + 1):
            threading.Thread(target=self.loop, args=(number,), daemon=True).start()
        while True:
            time.sleep(60)

    def loop(self, number: int) -> None:
        while True:
            try:
                source = pipeline.claim()
                if source is None:
                    time.sleep(POLL_S)
                    continue
                self.stdout.write(f'#{number} [{source.id}] {source}')
                pipeline.process(source)
                source.refresh_from_db()
                self.stdout.write(f'#{number} [{source.id}] {source.status}: {source.stage or source.error}')
            except Exception as error:  # noqa: BLE001 - oqim to'xtamasin
                self.stderr.write(f'#{number} navbat xatosi: {error}')
                connection.close()
                time.sleep(POLL_S)
