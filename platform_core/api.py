import json
import secrets

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import serializers, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.response import Response

from .models import Agent
from .services import calls
from .services.crypto import SecretUnreadable
from .services.tool_runner import run_tool


class GatewayRequestSerializer(serializers.Serializer):
    arguments = serializers.DictField(required=False, default=dict)
    # A test call in the browser has no phone number, so null is allowed.
    conversation_id = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=100, default=''
    )
    caller_phone = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=32, default=''
    )

    def validate(self, data):
        # Bland sends "{{from}}" as it is when a call has no such value, for example in the browser.
        for name in ['conversation_id', 'caller_phone']:
            if '{{' in (data[name] or ''):
                data[name] = ''
        data['arguments'] = {
            name: None if isinstance(value, str) and value.startswith('{{input.') else value
            for name, value in data['arguments'].items()
        }
        return data


def authenticated_agent(agent_id, token):
    agent = (
        Agent.objects.select_related('business')
        .filter(pk=agent_id, is_active=True, business__is_active=True)
        .first()
    )
    if agent is None or not agent.encrypted_gateway_token or not token:
        return None
    try:
        expected = agent.get_gateway_token()
    except SecretUnreadable:
        return None
    return agent if secrets.compare_digest(expected.encode(), token.encode()) else None


@api_view(['POST'])
@authentication_classes([])
@permission_classes([])  # The agent token below is the login.
def run_agent_tool(request, agent_id, tool_name):
    agent = authenticated_agent(agent_id, request.headers.get('X-Agent-Token', ''))
    if agent is None:
        return Response({'detail': 'Not allowed.'}, status=status.HTTP_401_UNAUTHORIZED)
    serializer = GatewayRequestSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = serializer.validated_data
    result = run_tool(
        agent,
        tool_name,
        data['arguments'],
        caller_phone=data['caller_phone'] or '',
        conversation_id=data['conversation_id'] or '',
    )
    # Always 200: a failed tool is a normal answer the agent must explain to the caller.
    return Response(result.for_agent())


@csrf_exempt
@require_POST
def bland_webhook(request):
    """A plain Django view: the signature covers the exact bytes of the body."""
    if not calls.is_genuine(request.body, request.headers.get('X-Webhook-Signature', '')):
        return JsonResponse({'detail': 'Invalid signature.'}, status=401)
    try:
        event = json.loads(request.body)
    except ValueError:
        return JsonResponse({'detail': 'Invalid JSON.'}, status=400)
    # Unknown events are accepted too, so Bland does not send them again.
    saved = calls.save_call(event) if isinstance(event, dict) else None
    return JsonResponse({'saved': saved is not None})
