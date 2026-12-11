import time

from django.core.management.base import BaseCommand
from uz_pipeline import pipeline
from uz_pipeline.models import Source

POLL_S = 3


class Command(BaseCommand):
    help = 'Navbatdagi manbalarni ketma-ket zanjirdan o‘tkazadi (bitta ishchi — bitta manba).'

    def handle(self, *args, **options):
        pipeline.root()
        # Oldingi ishchi uzilib qolgan bo'lsa, uning manbasi qayta navbatga tushadi.
        Source.objects.filter(status=Source.Status.RUNNING).update(status=Source.Status.QUEUED, stage='')
        self.stdout.write(f'Ishchi tayyor: {pipeline.root()}')
        while True:
            source = pipeline.claim()
            if source is None:
                time.sleep(POLL_S)
                continue
            self.stdout.write(f'[{source.id}] {source}')
            pipeline.process(source)
            source.refresh_from_db()
            self.stdout.write(f'[{source.id}] {source.status}: {source.stage or source.error}')
