from django.core.management.base import BaseCommand
from uz_pipeline import pipeline


class Command(BaseCommand):
    help = 'output/clean_dataset.jsonl ni qayta yozadi: past xavfli bo‘laklar va inson tuzatganlari.'

    def handle(self, *args, **options):
        total, human = pipeline.write_clean_dataset()
        self.stdout.write(f'Toza baza: {total} bo‘lak (auto {total - human}, inson {human})')
