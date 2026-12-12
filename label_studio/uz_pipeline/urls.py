from django.urls import path

from . import api, views

app_name = 'uz_pipeline'

urlpatterns = [
    path('uz/', views.landing_page, name='landing'),
    path('uz/projects/<int:pk>/sources/', views.sources_page, name='sources-page'),
    path('uz/projects/<int:pk>/review/', views.review_page, name='review-page'),
    path('api/uz/projects/<int:pk>/sources/', api.SourceListAPI.as_view(), name='source-list'),
    path('api/uz/projects/<int:pk>/review/', api.ReviewAPI.as_view(), name='review'),
    path('api/uz/projects/<int:pk>/review/next/', api.ReviewNextAPI.as_view(), name='review-next'),
    path('api/uz/usage/', api.UsageAPI.as_view(), name='usage'),
    path('api/uz/sources/<int:pk>/retry/', api.SourceRetryAPI.as_view(), name='source-retry'),
    path('api/uz/sources/<int:pk>/log/', api.SourceLogAPI.as_view(), name='source-log'),
    path('api/uz/tasks/<int:pk>/recut/', api.RecutAPI.as_view(), name='task-recut'),
]
