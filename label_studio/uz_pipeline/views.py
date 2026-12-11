from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import ensure_csrf_cookie
from projects.models import Project


@login_required
@ensure_csrf_cookie
def sources_page(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not project.has_permission(request.user):
        raise PermissionDenied()
    return render(request, 'uz_pipeline/sources.html', {'project': project})
