"""Tekshiruvchi faqat tekshirish sahifasi va unga kerakli API ni ko'radi; annotatsiyani faqat o'ziga
berilgan manba bo'lagiga yozadi va faqat o'zinikini o'zgartiradi. Admin uchun hech narsa o'zgarmaydi."""

import re

from django.http import JsonResponse
from django.shortcuts import redirect
from tasks.models import Annotation, Task

from . import roles

OPEN = re.compile(
    r'^/(uz/|uz/projects/\d+/review/|api/uz/projects/\d+/review/(next/)?|api/uz/tasks/\d+/recut/'
    r'|api/tasks/\d+/annotations/|api/annotations/\d+/'
    r'|api/current-user/whoami|data/local-files/.*|static/.*|react-app/.*|favicon.*|health'
    r'|(user/)?logout/?|user/(login|signup)/?.*)$'
)
TASK_ANNOTATIONS = re.compile(r'^/api/tasks/(\d+)/annotations/$')
ANNOTATION = re.compile(r'^/api/annotations/(\d+)/$')


def denied(text: str) -> JsonResponse:
    return JsonResponse({'detail': text}, status=403)


class ReviewerOnlyMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or roles.is_admin(user):
            return self.get_response(request)
        path = request.path
        if not OPEN.match(path):
            return denied('tekshiruvchiga yopiq') if path.startswith('/api/') else redirect('/uz/')
        if request.method != 'GET':
            error = self.annotation_error(request, path)
            if error:
                return denied(error)
        return self.get_response(request)

    @staticmethod
    def annotation_error(request, path) -> str:
        match = TASK_ANNOTATIONS.match(path)
        if match:
            task = Task.objects.filter(id=match[1]).select_related('project').first()
            if task and not roles.can_review(request.user, task.project, (task.data or {}).get('source', '')):
                return 'bu manba sizga berilmagan'
        match = ANNOTATION.match(path)
        if match:
            annotation = Annotation.objects.filter(id=match[1]).first()
            if annotation and annotation.completed_by_id != request.user.id:
                return 'boshqa tekshiruvchining tasdig‘i'
        return ''
