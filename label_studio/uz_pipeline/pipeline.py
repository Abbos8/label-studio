"""Manbani VAD_and_Pyannote zanjiridan (src/run.py) o'tkazadi va bo'laklarni loyihaga vazifa qilib yozadi.

Zanjir alohida Python muhitida (pyannote, yt-dlp) ishlaydi; bu yerdan faqat subprocess bilan chaqiriladi.
run.py oxirida 05_export_ls.py output/ls_tasks/<manba>.json va label_studio_config.xml ni yozadi.
"""

import json
import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.request
from contextlib import closing
from datetime import timedelta
from pathlib import Path

from data_import.serializers import ImportApiSerializer
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from io_storages.localfiles.functions import normalize_storage_path
from io_storages.localfiles.models import LocalFilesImportStorage
from projects.models import ProjectSummary
from tasks.models import Annotation, Task

from .models import Source

logger = logging.getLogger(__name__)

MODEL_VERSION = 'pyannote-3.1'
STAGE_SAVE_S = 3
VIDEO_ID = re.compile(r'[\w-]{11}')
CHANNEL = re.compile(r'https?://(www\.)?youtube\.com/(@[^/?#]+|channel/[^/?#]+|c/[^/?#]+)/?')
REJECT = ('Qayta kesish kerak', 'Shovqinli')
OVERLAP_LABEL = 'Ustma-ust'
USAGE_TTL_S = 60
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5))
_usage = {'at': 0.0, 'data': {}}
_claim_lock = threading.Lock()
_clean_lock = threading.Lock()


class Final(RuntimeError):
    """Qayta urinish foyda bermaydigan xato."""


def root() -> Path:
    if not settings.UZ_PIPELINE_ROOT:
        raise RuntimeError('UZ_PIPELINE_ROOT berilmagan (VAD_and_Pyannote papkasi).')
    return Path(settings.UZ_PIPELINE_ROOT)


def python() -> str:
    if settings.UZ_PIPELINE_PYTHON:
        return settings.UZ_PIPELINE_PYTHON
    venv = root() / '.venv'
    return str(venv / 'Scripts' / 'python.exe' if os.name == 'nt' else venv / 'bin' / 'python')


def short(model: str) -> str:
    parts = model.split(':')[-1].replace('\\', '/').strip('/').split('/')
    return parts[1] if len(parts) > 1 else parts[0]


# ------------------------------------------------------------ YouTube


def video_ids(url: str) -> list[str]:
    """Havoladagi videolar. Bitta video havolasi (playlist ichida bo'lsa ham) bitta id beradi."""
    if CHANNEL.fullmatch(url):
        url = url.rstrip('/') + '/videos'
    done = subprocess.run(
        [python(), '-m', 'yt_dlp', '--flat-playlist', '--no-playlist', '--ignore-errors', '--print', 'id', '--', url],
        capture_output=True,
        text=True,
        encoding='utf-8',
        errors='replace',
        timeout=900,
    )
    ids = [line.strip() for line in done.stdout.splitlines() if VIDEO_ID.fullmatch(line.strip())]
    if not ids:
        lines = done.stderr.strip().splitlines()
        raise RuntimeError(lines[-1] if lines else 'havolada video topilmadi')
    return list(dict.fromkeys(ids))


def expand(source: Source) -> bool:
    """Playlist yoki kanal bo'lsa, videolari alohida manba bo'lib navbatga qo'shiladi (True)."""
    ids = video_ids(source.url)
    if len(ids) == 1 and ids[0] in source.url:
        source.video_id = ids[0]
        source.save(update_fields=['video_id'])
        return False
    known = set(
        Source.objects.filter(project=source.project)
        .exclude(status=Source.Status.FAILED)
        .values_list('video_id', flat=True)
    )
    fresh = [
        Source(
            project=source.project,
            created_by=source.created_by,
            url=f'https://www.youtube.com/watch?v={video}',
            name=video,
            video_id=video,
        )
        for video in ids
        if video not in known
    ]
    Source.objects.bulk_create(fresh)
    finish(source, Source.Status.DONE, f'{len(fresh)} video navbatga qo‘shildi, {len(ids) - len(fresh)} tasi oldin bor edi')
    return True


# ------------------------------------------------------------ run.py


def read_line(text: str, state: dict) -> bool:
    """run.py chiqishidan bosqichni oladi; ko'rsatiladigan holat o'zgarsa True."""
    text = text.strip()
    if text.startswith('WAV: '):
        state['stem'] = re.split(r'[\\/]', text[5:])[-1].rsplit('.', 1)[0]
    if text.startswith('TAKROR: '):
        state['repeat'] = True
    heading = re.fullmatch(r'=== (.+) ===', text)
    counter = re.match(r'\[(\d+)/(\d+)\]', text)
    if heading:
        state.update(stage=heading.group(1), model='', detail='')
    elif text.startswith("Bo'laklar: ") and ' model: ' in text:
        state['model'] = state['detail'] = short(text.split(' model: ', 1)[1])
    elif counter and state.get('model'):
        state['detail'] = f"{state['model']}, {counter.group(1)}/{counter.group(2)} bo‘lak"
    else:
        return False
    return True


def stage_text(state: dict) -> str:
    return state.get('stage', '') + (f" ({state['detail']})" if state.get('detail') else '')


def chain_args(source: Source) -> list[str]:
    if source.chunk:
        return ['recut.py', source.chunk, str(source.interval)]
    return ['run.py', source.url or str(root() / source.file)]


def run_chain(source: Source) -> dict:
    log = log_path(source)
    log.parent.mkdir(parents=True, exist_ok=True)
    script, *args = chain_args(source)
    command = [python(), '-u', '-W', 'ignore', str(root() / 'src' / script), *args]
    process = subprocess.Popen(
        command,
        cwd=root(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
    )
    state, saved = {}, 0.0
    with log.open('w', encoding='utf-8') as handle:
        for line in process.stdout:
            handle.write(line)
            handle.flush()
            if read_line(line, state) and time.time() - saved >= STAGE_SAVE_S:
                source.stage = stage_text(state)
                source.save(update_fields=['stage'])
                saved = time.time()
    if process.wait() != 0 or not state.get('stem'):
        tail = [line.strip() for line in log.read_text(encoding='utf-8').splitlines() if line.strip()][-2:]
        raise RuntimeError(' | '.join(tail) or 'run.py xato bilan tugadi')
    return state


def log_path(source: Source) -> Path:
    return root() / 'output' / 'sources' / f'{source.id}.log'


# ------------------------------------------------------------ Label Studio


def ensure_storage(project) -> None:
    """Audio /data/local-files/ orqali faqat ulangan papkadan beriladi: bo'laklar va to'liq manba (data/clean)."""
    for folder in ('chunks', 'clean'):
        path = normalize_storage_path(str(root() / 'data' / folder))
        if not LocalFilesImportStorage.objects.filter(project=project, path=path).exists():
            LocalFilesImportStorage.objects.create(
                project=project, title=f'data/{folder}', path=path, use_blob_urls=True
            )


def import_chunks(source: Source, stem: str) -> int:
    """Shu manbaning belgilanmagan eski vazifalari yangisi bilan almashtiriladi; belgilanganiga tegilmaydi."""
    path = root() / 'output' / 'ls_tasks' / f'{stem}.json'
    tasks = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
    if not tasks:
        raise Final('audioda nutq topilmadi, bo‘lak chiqmadi')
    config = (root() / 'label_studio_config.xml').read_text(encoding='utf-8')
    project = source.project
    ensure_storage(project)
    with transaction.atomic():
        if project.label_config != config or project.model_version != MODEL_VERSION:
            project.label_config, project.model_version = config, MODEL_VERSION
            project.save(update_fields=['label_config', 'model_version'])
        old = Task.objects.filter(project=project, data__source=stem)
        labeled = set(old.filter(annotations__was_cancelled=False).values_list('id', flat=True))
        kept = {task.data.get('chunk') for task in Task.objects.filter(id__in=labeled).only('data')}
        old.exclude(id__in=labeled).delete()
        fresh = [task for task in tasks if task['data'].get('chunk') not in kept]
        summary = ProjectSummary.objects.select_for_update().get(project=project)
        serializer = ImportApiSerializer(data=fresh, many=True, context={'project': project})
        serializer.is_valid(raise_exception=True)
        created = serializer.save(project_id=project.id)
        summary.update_data_columns(created)
    project.update_tasks_counters_and_task_states(
        tasks_queryset=Task.objects.filter(id__in=[task.id for task in created]),
        maximum_annotations_changed=False,
        overlap_cohort_percentage_changed=False,
        tasks_number_changed=True,
    )
    return len(tasks)


# ------------------------------------------------------------ toza baza


def speaker_id(label: str) -> str:
    """'Spiker 2' -> 'SPEAKER_01', 'Ustma-ust' -> 'OVERLAP' (metadata.json dagi nom)."""
    if label == OVERLAP_LABEL:
        return 'OVERLAP'
    match = re.fullmatch(r'Spiker (\d+)', label)
    return f'SPEAKER_{int(match.group(1)) - 1:02d}' if match else label


def answer(result: list) -> dict:
    text, quality, speaker = '', '', ''
    for item in result or []:
        value = item.get('value', {})
        if item.get('from_name') == 'transcription' and value.get('text'):
            text = ' '.join(value['text']).strip()
        if item.get('from_name') == 'quality' and value.get('choices'):
            quality = value['choices'][0]
        if item.get('from_name') == 'kim' and value.get('choices'):
            speaker = speaker_id(value['choices'][0])
    return {'text': text, 'quality': quality, 'speaker': speaker}


def clean_rows(rows: list[dict], human: dict[str, dict]) -> list[dict]:
    """Inson tuzatgani (yaroqsiz sifatlisiz) va past xavfli bo'lakning g'olib matni."""
    clean = []
    for row in rows:
        reviewed = human.get(Path(row['chunk_path']).name)
        agreement = row.get('agreement', {})
        item = {
            'audio': row['chunk_path'],
            'text': (row.get('text') or '').strip(),
            'duration': row['duration'],
            'source': row.get('source', ''),
            'speaker': row.get('speaker', ''),
            'overlap_sec': row.get('overlap_sec', 0.0),
            'forced_cut': bool(row.get('forced_cut')),
            'asr_model': row.get('asr_model', ''),
        }
        if reviewed:
            if not reviewed['text'] or reviewed['quality'] in REJECT:
                continue
            item.update(text=reviewed['text'], origin='inson', speaker=reviewed.get('speaker') or item['speaker'])
        elif agreement.get('xavf') == 'past':
            item['origin'] = 'auto'
        else:
            continue
        item['kelishuv'] = agreement.get('kelishuv')
        clean.append(item)
    return clean


def chunk_rows() -> list[dict]:
    """Zanjirning bo'laklar bazasi (src/store.py yozadi), faqat o'qish uchun."""
    uri = (root() / 'data' / 'chunks.db').as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True, timeout=60)) as connection:
        return [json.loads(data) for (data,) in connection.execute('SELECT data FROM chunks ORDER BY rowid')]


def write_clean_dataset() -> tuple[int, int]:
    """output/clean_dataset.jsonl: (jami, inson)."""
    with _clean_lock:
        return _write_clean_dataset()


def _write_clean_dataset() -> tuple[int, int]:
    rows = chunk_rows()
    # Eski 8090 sahifasi belgilari; fork dagi annotatsiya ustun.
    legacy = root() / 'output' / 'review.json'
    human = json.loads(legacy.read_text(encoding='utf-8')) if legacy.is_file() else {}
    # shortcut: har safar hamma annotatsiya o'qiladi; 5-bosqichda o'zgargan vazifalar bo'yicha yangilanadi
    for annotation in Annotation.objects.filter(was_cancelled=False).select_related('task').order_by('id'):
        chunk = (annotation.task.data or {}).get('chunk')
        if chunk:
            human[chunk] = answer(annotation.result)
    clean = clean_rows(rows, human)
    target = root() / 'output' / 'clean_dataset.jsonl'
    part = target.with_suffix('.part')
    with part.open('w', encoding='utf-8') as handle:
        for item in clean:
            handle.write(json.dumps(item, ensure_ascii=False) + '\n')
    part.replace(target)
    return len(clean), sum(item['origin'] == 'inson' for item in clean)


# ------------------------------------------------------------ OpenRouter sarfi


def env_value(name: str) -> str:
    """Zanjirning .env idagi qiymat (kalit brauzerga chiqmaydi)."""
    path = root() / '.env'
    for line in path.read_text(encoding='utf-8').splitlines() if path.is_file() else []:
        key, sep, value = line.partition('=')
        if sep and key.strip() == name:
            return value.strip().strip('"\'')
    return ''


def openrouter_usage() -> dict:
    """Kalit sarfi, $: bugun, hafta, jami, kalit limiti va qoldig'i. USAGE_TTL_S soniya keshlanadi."""
    if time.time() - _usage['at'] < USAGE_TTL_S:
        return _usage['data']
    key, data = env_value('OPENROUTER_API_KEY'), {}
    if key:
        request = urllib.request.Request('https://openrouter.ai/api/v1/key', headers={'Authorization': f'Bearer {key}'})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                info = json.load(response)['data']
            data = {name: info.get(name) for name in ('usage_daily', 'usage_weekly', 'usage', 'limit', 'limit_remaining')}
        except (OSError, ValueError, KeyError) as error:
            data = {'error': f'OpenRouter javob bermadi: {error}'}
    _usage.update(at=time.time(), data=data)
    return data


# ------------------------------------------------------------ navbat


def finish(source: Source, status: str, stage: str = '', error: str = '') -> None:
    source.status, source.stage, source.error, source.finished_at = status, stage, error, timezone.now()
    source.save(update_fields=['status', 'stage', 'error', 'finished_at'])


def claim() -> Source | None:
    """Navbatdagi birinchi ish. Qayta kesish yolg'iz ishlaydi: u manbaning bo'laklarini almashtiradi,
    shu manbani parallel ishlayotgan kelishuv esa eski qatorlarni qaytarib yozib qo'yishi mumkin."""
    with _claim_lock:
        running = Source.objects.filter(status=Source.Status.RUNNING)
        if running.exclude(chunk='').exists():
            return None
        ready = Source.objects.filter(status=Source.Status.QUEUED).exclude(retry_at__gt=timezone.now())
        if running.exists():
            ready = ready.filter(chunk='')
        for source in ready[:5]:
            taken = Source.objects.filter(id=source.id, status=Source.Status.QUEUED).update(
                status=Source.Status.RUNNING, stage='boshlanmoqda', started_at=timezone.now()
            )
            if taken:
                source.refresh_from_db()
                return source
    return None


def fail(source: Source, error: Exception) -> None:
    """Navbatga qaytaradi (RETRY_DELAYS dan keyin) yoki urinish tugasa xato."""
    source.attempts += 1
    text = str(error)[:1000]
    if isinstance(error, Final) or source.attempts > len(RETRY_DELAYS):
        source.retry_at = None
        source.save(update_fields=['attempts', 'retry_at'])
        finish(source, Source.Status.FAILED, error=text)
        return
    delay = RETRY_DELAYS[source.attempts - 1]
    source.retry_at = timezone.now() + delay
    source.status, source.error = Source.Status.QUEUED, text
    source.stage = f'qayta urinish {source.attempts + 1}/{len(RETRY_DELAYS) + 1}, {delay.seconds // 60} daq dan keyin'
    source.save(update_fields=['attempts', 'retry_at', 'status', 'error', 'stage'])


def process(source: Source) -> None:
    try:
        if source.url and not source.video_id and expand(source):
            return
        state = run_chain(source)
        source.stem = state['stem']
        source.chunk_count = import_chunks(source, source.stem)
        source.save(update_fields=['stem', 'chunk_count'])
        repeat = state.get('repeat')
        status = Source.Status.REPEAT if repeat else Source.Status.DONE
        note = 'qayta kesildi' if source.chunk else 'avval ishlangan, bo‘laklar yangilandi' if repeat else 'tayyor'
        finish(source, status, f'{note}: {source.chunk_count} bo‘lak')
        write_clean_dataset()
    except Exception as error:  # noqa: BLE001 - xato sahifada ko'rinsin, navbat to'xtamasin
        logger.exception('Manba %s xato', source.id)
        fail(source, error)
