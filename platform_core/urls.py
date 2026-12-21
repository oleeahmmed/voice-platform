from django.urls import path

from . import api

urlpatterns = [
    path('gateway/<int:agent_id>/<slug:tool_name>/', api.run_agent_tool, name='gateway-tool'),
    path('webhooks/elevenlabs/', api.elevenlabs_webhook, name='elevenlabs-webhook'),
]
