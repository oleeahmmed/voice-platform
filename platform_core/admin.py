import json

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils.html import format_html

from .forms import (
    AgentForm,
    ApiConnectionForm,
    PhoneNumberForm,
    ToolParameterFormSet,
    ToolTestForm,
)
from .models import (
    Agent,
    ApiConnection,
    Business,
    Call,
    Knowledge,
    PhoneNumber,
    Tool,
    ToolCall,
    ToolParameter,
)
from .services import elevenlabs, phone_numbers
from .services.prompts import build_prompt
from .services.tool_hints import explain
from .services.tool_runner import preview_tool, test_tool

admin.site.site_header = 'Voice Platform'
admin.site.site_title = 'Voice Platform'
admin.site.index_title = 'Manage businesses and agents'


class AgentInline(admin.StackedInline):
    model = Agent
    extra = 0
    show_change_link = True
    fields = ['name', 'greeting', 'instructions', 'transfer_phone', 'is_active']


class KnowledgeInline(admin.StackedInline):
    model = Knowledge
    extra = 0
    fields = ['title', 'content', 'is_active']


@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ['name', 'industry', 'timezone', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'industry']
    inlines = [AgentInline, KnowledgeInline]


@admin.register(Agent)
class AgentAdmin(admin.ModelAdmin):
    form = AgentForm
    filter_horizontal = ['tools']
    list_display = ['name', 'business', 'transfer_phone', 'max_call_minutes', 'is_active']
    list_filter = ['is_active', 'business']
    list_select_related = ['business']
    search_fields = ['name', 'business__name']
    readonly_fields = ['publish_status', 'final_prompt']
    fieldsets = [
        (None, {'fields': ['business', 'name', 'is_active', 'publish_status']}),
        ('Conversation', {'fields': ['greeting', 'instructions']}),
        ('Voice and call', {
            'fields': ['voice_id', 'llm_model', 'transfer_phone', 'max_call_minutes'],
        }),
        ('Tools', {'fields': ['tools']}),
        ('Preview', {'fields': ['final_prompt']}),
    ]

    @admin.display(description='Publish status')
    def publish_status(self, agent):
        if agent is None or not agent.published_at:
            return 'Not published'
        when = f'{agent.published_at:%Y-%m-%d %H:%M} UTC'
        if elevenlabs.is_up_to_date(agent):
            return f'Published {when}'
        return f'Changed since the last publish ({when}). Publish again to use the changes.'

    def get_urls(self):
        publish_url = path(
            '<int:agent_id>/publish/',
            self.admin_site.admin_view(self.publish_view),
            name='platform_core_agent_publish',
        )
        return [publish_url, *super().get_urls()]

    def publish_view(self, request, agent_id):
        agent = get_object_or_404(Agent.objects.select_related('business'), pk=agent_id)
        if not self.has_change_permission(request, agent):
            raise PermissionDenied
        if request.method == 'POST':
            try:
                remarks = elevenlabs.publish(agent)
            except elevenlabs.PublishError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, f'{agent} is published.')
                for remark in remarks:
                    messages.warning(request, remark)
                return redirect('admin:platform_core_agent_change', agent.pk)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Publish {agent.name}',
            'opts': self.opts,
            'agent': agent,
            'status': self.publish_status(agent),
            'payload': elevenlabs.agent_payload(agent, []),
            'tools': elevenlabs.tools_to_publish(agent),
            'problems': elevenlabs.problems(agent),
            'warnings': elevenlabs.warnings(agent),
        }
        return TemplateResponse(request, 'admin/platform_core/agent/publish.html', context)

    @admin.display(description='Final prompt (last saved version)')
    def final_prompt(self, agent):
        if agent is None or agent.pk is None:
            return 'Save the agent first to see the preview.'
        return format_html(
            '<pre style="white-space: pre-wrap; margin: 0">{}</pre>', build_prompt(agent)
        )


@admin.register(Knowledge)
class KnowledgeAdmin(admin.ModelAdmin):
    list_display = ['title', 'business', 'is_active']
    list_filter = ['is_active', 'business']
    list_select_related = ['business']
    search_fields = ['title', 'content', 'business__name']


@admin.register(ApiConnection)
class ApiConnectionAdmin(admin.ModelAdmin):
    form = ApiConnectionForm
    list_display = ['name', 'business', 'base_url', 'auth_type', 'secret_saved', 'is_active']
    list_filter = ['is_active', 'business']
    list_select_related = ['business']
    search_fields = ['name', 'base_url', 'business__name']
    readonly_fields = ['secret_saved']
    fieldsets = [
        (None, {'fields': ['business', 'name', 'base_url', 'timeout_seconds', 'is_active']}),
        ('Login', {
            'fields': ['auth_type', 'header_name', 'username', 'new_secret', 'secret_saved'],
        }),
    ]

    @admin.display(description='Secret saved', boolean=True)
    def secret_saved(self, connection):
        return connection.has_secret


class ToolParameterInline(admin.StackedInline):
    model = ToolParameter
    formset = ToolParameterFormSet
    extra = 0
    fields = [
        ('name', 'api_name'),
        ('source', 'data_type', 'location', 'required'),
        'description',
        'fixed_value',
    ]


@admin.register(Tool)
class ToolAdmin(admin.ModelAdmin):
    list_display = ['name', 'connection', 'method', 'path', 'is_active']
    list_filter = ['is_active', 'method', 'connection__business']
    list_select_related = ['connection__business']
    search_fields = ['name', 'description', 'connection__name', 'connection__business__name']
    inlines = [ToolParameterInline]

    def get_urls(self):
        test_url = path(
            '<int:tool_id>/test/',
            self.admin_site.admin_view(self.test_view),
            name='platform_core_tool_test',
        )
        return [test_url, *super().get_urls()]

    def test_view(self, request, tool_id):
        tool = get_object_or_404(Tool.objects.select_related('connection__business'), pk=tool_id)
        if not self.has_change_permission(request, tool):
            raise PermissionDenied
        action = request.POST.get('action', '')
        form = ToolTestForm(request.POST or None, tool=tool, action=action)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Test {tool.name}',
            'opts': self.opts,
            'tool': tool,
            'form': form,
            'inactive': not (tool.is_active and tool.connection.is_active),
        }
        if request.method == 'POST' and form.is_valid():
            values = form.arguments()
            caller_phone = form.cleaned_data.get('caller_phone', '')
            if action == 'preview':
                context['preview'] = preview_tool(tool, values, caller_phone=caller_phone)
            elif action == 'run':
                result = test_tool(tool, values, caller_phone=caller_phone)
                # Every run needs its own confirmation.
                data = request.POST.copy()
                data.pop('confirm', None)
                context['form'] = ToolTestForm(data, tool=tool)
                context.update(
                    result=result,
                    hint=explain(result),
                    duration_ms=result.duration_ms,
                    agent_view=json.dumps(result.for_agent(), indent=2, ensure_ascii=False),
                )
        return TemplateResponse(
            request, 'admin/platform_core/tool/test_tool.html', context
        )


@admin.register(ToolCall)
class ToolCallAdmin(admin.ModelAdmin):
    list_display = [
        'created_at', 'tool_name', 'agent', 'is_test', 'outcome', 'http_status', 'duration_ms', 'detail',
    ]
    list_filter = ['is_test', 'outcome', 'agent__business', 'created_at']
    list_select_related = ['agent__business']
    search_fields = ['tool_name', 'conversation_id']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(PhoneNumber)
class PhoneNumberAdmin(admin.ModelAdmin):
    form = PhoneNumberForm
    list_display = ['phone_number', 'label', 'agent', 'connection_status']
    list_select_related = ['agent__business']
    search_fields = ['phone_number', 'label', 'agent__name', 'agent__business__name']
    readonly_fields = ['connection_status']
    fields = [
        'phone_number', 'label', 'agent', 'twilio_account_sid', 'new_token', 'connection_status',
    ]

    def get_readonly_fields(self, request, obj=None):
        # ElevenLabs knows this number, so another number must be a new entry.
        connected = ['phone_number'] if obj and obj.provider_phone_id else []
        return [*self.readonly_fields, *connected]

    @admin.display(description='Status')
    def connection_status(self, number):
        return phone_numbers.status(number) if number and number.pk else 'Not connected'

    def get_urls(self):
        connect_url = path(
            '<int:number_id>/connect/',
            self.admin_site.admin_view(self.connect_view),
            name='platform_core_phonenumber_connect',
        )
        return [connect_url, *super().get_urls()]

    def connect_view(self, request, number_id):
        number = get_object_or_404(PhoneNumber.objects.select_related('agent'), pk=number_id)
        if not self.has_change_permission(request, number):
            raise PermissionDenied
        if request.method == 'POST':
            try:
                phone_numbers.connect(number)
            except elevenlabs.PublishError as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, phone_numbers.status(number))
                return redirect('admin:platform_core_phonenumber_change', number.pk)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Connect {number}',
            'opts': self.opts,
            'number': number,
            'status': phone_numbers.status(number),
            'problems': phone_numbers.problems(number),
        }
        return TemplateResponse(request, 'admin/platform_core/phonenumber/connect.html', context)


@admin.register(Call)
class CallAdmin(admin.ModelAdmin):
    list_display = [
        'started_at', 'agent', 'caller_phone', 'title', 'result', 'duration_seconds', 'cost_usd',
    ]
    list_filter = ['result', 'direction', 'agent__business', 'started_at']
    list_select_related = ['agent__business']
    search_fields = ['caller_phone', 'title', 'summary', 'transcript', 'conversation_id']
    readonly_fields = ['tools_used']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description='Tools used')
    def tools_used(self, call):
        used = ToolCall.objects.filter(conversation_id=call.conversation_id).order_by('created_at')
        return ', '.join(f'{item.tool_name} ({item.get_outcome_display()})' for item in used) or '-'
