from datetime import timedelta

import pytest
from django.utils import timezone
from organizations.models import Organization
from projects.models import Project
from users.models import User
from uz_pipeline import pipeline
from uz_pipeline.models import Source
from uz_pipeline.pipeline import answer, clean_rows, read_line, stage_text


@pytest.fixture
def project():
    user = User.objects.create(email='ishchi@uz.local')
    organization = Organization.create_organization(created_by=user, title='uz')
    return Project.objects.create(title='uz', organization=organization, created_by=user)


@pytest.mark.django_db
def test_claim_runs_recut_alone_and_waits_for_retry_time(project):
    later = Source.objects.create(project=project, url='a', retry_at=timezone.now() + timedelta(minutes=1))
    recut = Source.objects.create(project=project, chunk='x.wav', interval=1.0)
    first = Source.objects.create(project=project, url='b')
    second = Source.objects.create(project=project, url='c')
    assert pipeline.claim() == recut
    assert pipeline.claim() is None
    pipeline.finish(recut, Source.Status.DONE)
    assert pipeline.claim() == first
    assert pipeline.claim() == second
    assert pipeline.claim() is None
    later.retry_at = timezone.now()
    later.save()
    assert pipeline.claim() == later


@pytest.mark.django_db
def test_fail_retries_then_gives_up(project):
    source = Source.objects.create(project=project, url='a')
    for _ in pipeline.RETRY_DELAYS:
        pipeline.fail(source, RuntimeError('tarmoq'))
        assert source.status == Source.Status.QUEUED and source.retry_at and source.error == 'tarmoq'
    pipeline.fail(source, RuntimeError('tarmoq'))
    assert source.status == Source.Status.FAILED and source.retry_at is None
    final = Source.objects.create(project=project, url='b')
    pipeline.fail(final, pipeline.Final('nutq yo‘q'))
    assert final.status == Source.Status.FAILED and final.attempts == 1


def test_env_value_reads_pipeline_env(tmp_path, monkeypatch):
    (tmp_path / '.env').write_text('# izoh\nOPENROUTER_API_KEY = "abc"\nOTHER=1\n', encoding='utf-8')
    monkeypatch.setattr(pipeline, 'root', lambda: tmp_path)
    assert pipeline.env_value('OPENROUTER_API_KEY') == 'abc'
    assert pipeline.env_value('MISSING') == ''


def test_read_line_follows_run_py_output():
    state = {}
    assert not read_line('##### 1/1: https://youtu.be/x', state)
    assert not read_line(r'WAV: C:\VAD\data\raw\Yaxshi_suhbat.wav', state)
    assert state['stem'] == 'Yaxshi_suhbat'
    assert read_line('=== 4. Transkripsiya ===', state)
    assert read_line("Bo'laklar: 10  transkripsiya qilinadi: 4  model: openrouter:google/gemini-3.6-flash", state)
    assert read_line('[2/4] Yaxshi_suhbat_0001_SPEAKER_00.wav  3.1 s', state)
    assert stage_text(state) == '4. Transkripsiya (gemini-3.6-flash, 2/4 bo‘lak)'
    read_line('TAKROR: Yaxshi_suhbat avval bo\'laklangan', state)
    assert state['repeat']


def test_clean_rows_takes_low_risk_and_accepted_human_text():
    def row(name, risk):
        return {'chunk_path': f'data/chunks/{name}', 'text': 'model', 'duration': 1.0, 'agreement': {'xavf': risk}}

    rows = [row('a.wav', 'past'), row('b.wav', 'bahsli'), row('c.wav', 'bahsli'), row('d.wav', 'past')]
    human = {
        'b.wav': {'text': 'inson', 'quality': 'Toza'},
        'c.wav': {'text': 'inson', 'quality': 'Shovqinli'},
        'd.wav': {'text': '', 'quality': ''},
    }
    clean = {item['audio'].rsplit('/', 1)[-1]: item for item in clean_rows(rows, human)}
    assert set(clean) == {'a.wav', 'b.wav'}
    assert clean['a.wav']['origin'] == 'auto' and clean['a.wav']['text'] == 'model'
    assert clean['b.wav']['origin'] == 'inson' and clean['b.wav']['text'] == 'inson'


def test_answer_reads_review_page_result():
    def choice(name, value):
        return {'from_name': name, 'type': 'choices', 'value': {'choices': [value]}}

    result = [
        {'from_name': 'transcription', 'type': 'textarea', 'value': {'text': [' salom ']}},
        choice('quality', 'Toza'),
        choice('kim', 'Spiker 2'),
    ]
    assert answer(result) == {'text': 'salom', 'quality': 'Toza', 'speaker': 'SPEAKER_01'}
    assert answer([choice('kim', 'Ustma-ust')])['speaker'] == 'OVERLAP'
