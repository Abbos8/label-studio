"""Ikki rol. Admin: tashkilot egasi yoki is_staff (manage.py uz_admin). Qolganlar tekshiruvchi:
faqat o'ziga berilgan manbalarni tekshiradi, LS ning o'z sahifalari va manbalar navbati yopiq."""

from django.db import IntegrityError, transaction
from django.db.models import Min
from tasks.models import Task

from .models import Assignment, Source


def is_admin(user) -> bool:
    organization = getattr(user, 'active_organization', None)
    return user.is_staff or user.is_superuser or (organization is not None and organization.created_by_id == user.id)


def stems(project) -> list[str]:
    """Loyihaning manbalari, eng yangisi birinchi."""
    query = project.uz_sources.filter(chunk='').exclude(stem='').values('stem').annotate(first=Min('id'))
    return [item['stem'] for item in query.order_by('-first')]


def can_review(user, project, stem: str) -> bool:
    return is_admin(user) or Assignment.objects.filter(project=project, stem=stem, reviewer=user).exists()


def visible_stems(user, project) -> list[str]:
    if is_admin(user):
        return stems(project)
    mine = set(Assignment.objects.filter(project=project, reviewer=user).values_list('stem', flat=True))
    return [stem for stem in stems(project) if stem in mine]


def open_stems(project) -> list[str]:
    """Hech kimga berilmagan va tasdiqlanmagan bo'lagi bor manbalar, eskisi birinchi."""
    taken = set(project.uz_assignments.values_list('stem', flat=True))
    todo = set(
        Task.objects.filter(project=project, is_labeled=False).values_list('data__source', flat=True).distinct()
    )
    return [stem for stem in reversed(stems(project)) if stem not in taken and stem in todo]


def take_next(user, project) -> str:
    """Keyingi bo'sh manbani tekshiruvchiga beradi; bo'sh manba qolmasa ''."""
    for stem in open_stems(project):
        try:
            with transaction.atomic():
                Assignment.objects.create(project=project, stem=stem, reviewer=user)
            return stem
        except IntegrityError:
            continue
    return ''


def reviewers(project) -> dict[str, str]:
    """stem -> tekshiruvchi email."""
    return dict(project.uz_assignments.values_list('stem', 'reviewer__email'))


def landing(user) -> str:
    """Kirgandan keyingi sahifa."""
    if is_admin(user):
        return '/projects/'
    assignment = Assignment.objects.filter(reviewer=user).order_by('-id').first()
    if assignment:
        return f'/uz/projects/{assignment.project_id}/review/'
    source = Source.objects.filter(project__organization=user.active_organization).exclude(stem='').first()
    return f'/uz/projects/{source.project_id}/review/' if source else ''
