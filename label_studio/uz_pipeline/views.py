from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import ensure_csrf_cookie
from projects.models import Project

from . import pipeline


def project_page(request, pk: int) -> Project:
    project = get_object_or_404(Project, pk=pk)
    if not project.has_permission(request.user):
        raise PermissionDenied()
    return project


@login_required
@ensure_csrf_cookie
def sources_page(request, pk):
    return render(request, 'uz_pipeline/sources.html', {'project': project_page(request, pk)})


@login_required
@ensure_csrf_cookie
def review_page(request, pk):
    project = project_page(request, pk)
    pipeline.ensure_storage(project)
    return render(request, 'uz_pipeline/review.html', {'project': project})
