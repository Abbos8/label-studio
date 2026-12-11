import re
import uuid
from pathlib import Path

from django.shortcuts import get_object_or_404
from projects.models import Project
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from . import pipeline
from .models import Source

URL = re.compile(r'https?://\S+')
MEDIA = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma', '.mp4', '.mkv', '.webm', '.mov', '.avi'}
LOG_LINES = 200


def project_for(request, pk: int) -> Project:
    project = get_object_or_404(Project, pk=pk)
    if not project.has_permission(request.user):
        raise PermissionDenied()
    return project


def source_for(request, pk: int) -> Source:
    source = get_object_or_404(Source, pk=pk)
    project_for(request, source.project_id)
    return source


def safe_name(name: str) -> str:
    return re.sub(r'[^\w.\-]+', '_', Path(name).name).strip('._') or 'fayl'


def as_dict(source: Source, queued: list[int], busy: bool) -> dict:
    ahead = queued.index(source.id) + busy if source.id in queued else None
    return {
        'id': source.id,
        'name': source.name or source.url or source.file,
        'url': source.url,
        'status': source.status,
        'stage': source.stage,
        'error': source.error,
        'ahead': ahead,
        'chunk_count': source.chunk_count,
        'created_at': source.created_at,
        'started_at': source.started_at,
        'finished_at': source.finished_at,
    }


class SourceListAPI(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def get(self, request, pk):
        project = project_for(request, pk)
        queued = list(Source.objects.filter(status=Source.Status.QUEUED).values_list('id', flat=True))
        busy = Source.objects.filter(status=Source.Status.RUNNING).exists()
        sources = project.uz_sources.order_by('-id')[:500]
        return Response([as_dict(source, queued, busy) for source in sources])

    def post(self, request, pk):
        project = project_for(request, pk)
        urls = [line.strip() for line in str(request.data.get('urls', '')).splitlines() if line.strip()]
        bad = next((url for url in urls if not URL.fullmatch(url)), None)
        if bad:
            raise ValidationError({'urls': f'havola emas: {bad}'})
        uploads = request.FILES.getlist('files')
        bad = next((f.name for f in uploads if Path(f.name).suffix.lower() not in MEDIA), None)
        if bad:
            raise ValidationError({'files': f'audio/video fayl emas: {bad}'})
        if not urls and not uploads:
            raise ValidationError({'urls': 'havola yoki fayl bering'})
        created = [Source(project=project, created_by=request.user, url=url, name=url) for url in urls]
        for upload in uploads:
            relative = Path('data', 'incoming', f'{uuid.uuid4().hex[:8]}_{safe_name(upload.name)}')
            target = pipeline.root() / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open('wb') as handle:
                for block in upload.chunks():
                    handle.write(block)
            created.append(
                Source(project=project, created_by=request.user, file=relative.as_posix(), name=upload.name)
            )
        Source.objects.bulk_create(created)
        return Response({'created': len(created)}, status=201)


class SourceRetryAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        source = source_for(request, pk)
        if source.status != Source.Status.FAILED:
            raise ValidationError({'status': 'faqat xato bergan manba qayta navbatga qo‘yiladi'})
        source.status, source.stage, source.error = Source.Status.QUEUED, '', ''
        source.save(update_fields=['status', 'stage', 'error'])
        return Response({'status': source.status})


class SourceLogAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        log = pipeline.log_path(source_for(request, pk))
        lines = log.read_text(encoding='utf-8', errors='replace').splitlines() if log.is_file() else []
        return Response({'log': '\n'.join(lines[-LOG_LINES:])})
