from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from platform_core.health import healthz

urlpatterns = [
    path('', RedirectView.as_view(pattern_name='admin:index')),
    path('healthz', healthz),
    path('admin/', admin.site.urls),
    path('api/', include('platform_core.urls')),
]
