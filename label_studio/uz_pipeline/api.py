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
from tasks.models import Annotation, Task

from . import pipeline, roles
from .models import Source

URL = re.compile(r'https?://\S+')
MEDIA = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma', '.mp4', '.mkv', '.webm', '.mov', '.avi'}
LOG_LINES = 200
MIN_INTERVAL = 0.5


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


def as_dict(source: Source, queued: list[int], busy: int) -> dict:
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
        busy = Source.objects.filter(status=Source.Status.RUNNING).count()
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


class UsageAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(pipeline.openrouter_usage())


class SourceRetryAPI(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        source = source_for(request, pk)
        if source.status != Source.Status.FAILED:
            raise ValidationError({'status': 'faqat xato bergan manba qayta navbatga qo‘yiladi'})
        source.status, source.stage, source.error = Source.Status.QUEUED, '', ''
        source.attempts, source.retry_at = 0, None
        source.save(update_fields=['status', 'stage', 'error', 'attempts', 'retry_at'])
        return Response({'status': source.status})


class SourceLogAPI(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        log = pipeline.log_path(source_for(request, pk))
        lines = log.read_text(encoding='utf-8', errors='replace').splitlines() if log.is_file() else []
        return Response({'log': '\n'.join(lines[-LOG_LINES:])})


# ------------------------------------------------------------ tekshirish sahifasi


def review_row(task: Task) -> dict:
    data, extra = task.data, task.data.get('uz') or {}
    return {
        'task': task.id,
        'chunk': data.get('chunk', ''),
        'audio': data.get('audio', ''),
        'source': data.get('source', ''),
        'start_sec': float(extra.get('start_sec', data.get('source_start')) or 0),
        'end_sec': float(extra.get('end_sec', data.get('source_end')) or 0),
        'duration': float(data.get('duration') or 0),
        'speaker': data.get('speaker', ''),
        'text': data.get('text', ''),
        'forced_cut': data.get('forced_cut') in (True, 'True', 'true'),
        'segments': extra.get('segments') or [],
        'overlaps': extra.get('overlaps') or [],
        'recut_from': extra.get('recut_from', ''),
        'view': extra.get('view') or {},
        'agreement': {key: data.get(key) for key in ('xavf', 'kelishuv', 'bahsli_soz')},
    }


def recut_state(project: Project, user) -> dict:
    jobs = project.uz_sources.exclude(chunk='')
    pending = list(jobs.filter(status__in=[Source.Status.QUEUED, Source.Status.RUNNING]).values_list('chunk', flat=True))
    last = jobs.filter(created_by=user).order_by('-id').first()
    return {
        'running': bool(pending),
        'chunks': pending,
        'error': last.error if last and last.status == Source.Status.FAILED else '',
    }


class ReviewAPI(APIView):
    """Bitta manbaning bo'laklari, ularning oxirgi annotatsiyasi va qayta kesish holati."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        project = project_for(request, pk)
        tasks = Task.objects.filter(project=project)
        stems = roles.visible_stems(request.user, project)
        assigned = roles.reviewers(project)
        # shortcut: har manba uchun ikki COUNT; manbalar ko'paysa bitta GROUP BY ga o'tadi
        sources = [
            {
                'name': stem,
                'total': tasks.filter(data__source=stem).count(),
                'done': tasks.filter(data__source=stem, is_labeled=True).count(),
                'reviewer': assigned.get(stem, ''),
            }
            for stem in stems
        ]
        stem = request.query_params.get('source', '')
        if stem not in stems:
            stem = stems[0] if stems else ''
        rows = [review_row(task) for task in tasks.filter(data__source=stem).order_by('id')]
        rows.sort(key=lambda row: row['start_sec'])
        reviews = {}
        annotations = Annotation.objects.filter(
            task__in=[row['task'] for row in rows], was_cancelled=False
        ).select_related('completed_by')
        for annotation in annotations.order_by('id'):
            reviews[annotation.task_id] = {
                'id': annotation.id,
                'by': getattr(annotation.completed_by, 'email', ''),
                **pipeline.answer(annotation.result),
            }
        return Response(
            {
                'source': stem,
                'sources': sources,
                'rows': rows,
                'reviews': reviews,
                'recut': recut_state(project, request.user),
                'open': len(roles.open_stems(project)),
            }
        )


class ReviewNextAPI(APIView):
    """Keyingi hech kimga berilmagan manbani shu foydalanuvchiga beradi."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        stem = roles.take_next(request.user, project_for(request, pk))
        if not stem:
            raise ValidationError({'source': 'tekshirilmagan bo‘sh manba qolmadi'})
        return Response({'source': stem}, status=201)


class RecutAPI(APIView):
    """Bo'lakni interval bo'yicha qayta kesish ishini navbatga qo'yadi."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        task = get_object_or_404(Task, pk=pk)
        project = project_for(request, task.project_id)
        if not roles.can_review(request.user, project, task.data.get('source', '')):
            raise PermissionDenied('bu manba sizga berilmagan')
        chunk, duration = task.data.get('chunk', ''), float(task.data.get('duration') or 0)
        try:
            interval = float(request.data.get('interval'))
        except (TypeError, ValueError):
            raise ValidationError({'interval': 'son bo‘lsin'})
        if not MIN_INTERVAL <= interval < duration:
            raise ValidationError({'interval': f'{MIN_INTERVAL} s dan {duration:.1f} s gacha bo‘lsin'})
        if task.annotations.filter(was_cancelled=False).exists():
            raise ValidationError({'chunk': 'tasdiqlangan bo‘lak kesilmaydi, avval tasdiqni bekor qiling'})
        if recut_state(project, request.user)['chunks']:
            raise ValidationError({'chunk': 'oldingi qayta kesish hali tugamadi'})
        Source.objects.create(
            project=project,
            created_by=request.user,
            chunk=chunk,
            interval=interval,
            name=f'Qayta kesish: {chunk} ({interval:g} s)',
        )
        return Response({'chunk': chunk}, status=201)
