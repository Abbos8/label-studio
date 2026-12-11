from django.urls import path

from . import api, views

app_name = 'uz_pipeline'

urlpatterns = [
    path('uz/projects/<int:pk>/sources/', views.sources_page, name='sources-page'),
    path('api/uz/projects/<int:pk>/sources/', api.SourceListAPI.as_view(), name='source-list'),
    path('api/uz/sources/<int:pk>/retry/', api.SourceRetryAPI.as_view(), name='source-retry'),
    path('api/uz/sources/<int:pk>/log/', api.SourceLogAPI.as_view(), name='source-log'),
]
