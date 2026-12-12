"""Manba: YouTube havola, playlist/kanal yoki fayl. Bo'laklari shu loyihaga vazifa bo'lib tushadi.

chunk berilgan yozuv manba emas, shu bo'lakni interval bo'yicha qayta kesish ishi. U manbalar bilan
bitta navbatda turadi va yolg'iz ishlaydi (pipeline.claim).

Xato bergan ish retry_at dan keyin qayta olinadi (attempts — shu paytgacha urinishlar soni).
"""

from django.conf import settings
from django.db import models


class Source(models.Model):
    class Status(models.TextChoices):
        QUEUED = 'navbatda'
        RUNNING = 'ishlanmoqda'
        DONE = 'tayyor'
        REPEAT = 'takror'
        FAILED = 'xato'

    project = models.ForeignKey('projects.Project', on_delete=models.CASCADE, related_name='uz_sources')
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    url = models.TextField(blank=True, default='')
    file = models.TextField(blank=True, default='', help_text='UZ_PIPELINE_ROOT ga nisbatan yo‘l')
    name = models.TextField(blank=True, default='')
    video_id = models.CharField(max_length=64, blank=True, default='', db_index=True)
    chunk = models.TextField(blank=True, default='')
    interval = models.FloatField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.QUEUED, db_index=True)
    stage = models.TextField(blank=True, default='')
    error = models.TextField(blank=True, default='')
    stem = models.TextField(blank=True, default='')
    chunk_count = models.IntegerField(default=0)
    attempts = models.IntegerField(default=0)
    retry_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.name or self.url or self.file


class Assignment(models.Model):
    """Manba (stem) bitta tekshiruvchiga beriladi: uning bo'laklarini boshqa tekshiruvchi ko'rmaydi."""

    project = models.ForeignKey('projects.Project', on_delete=models.CASCADE, related_name='uz_assignments')
    stem = models.TextField()
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='uz_assignments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['project', 'stem'], name='uz_assignment_unique_stem')]
