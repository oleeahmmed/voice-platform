import secrets

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .services import crypto
from .validators import (
    PLACEHOLDER,
    header_validator,
    identifier_validator,
    phone_validator,
    twilio_sid_validator,
    validate_base_url,
    validate_path,
    validate_response_fields,
    validate_timezone,
)


class Business(models.Model):
    name = models.CharField(max_length=120, unique=True)
    industry = models.CharField(
        max_length=120, help_text='For example: online grocery, dental clinic.'
    )
    timezone = models.CharField(
        max_length=64,
        default='America/New_York',
        validators=[validate_timezone],
        help_text='For example: America/New_York, America/Chicago, America/Los_Angeles.',
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'businesses'

    def __str__(self):
        return self.name


class Agent(models.Model):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name='agents')
    name = models.CharField(max_length=60, help_text='The name the agent says to callers.')
    greeting = models.TextField(
        help_text='First sentence of every call. Say that this is an AI and the call may be recorded.'
    )
    instructions = models.TextField(
        help_text='What this agent should do for callers. Safety rules are added automatically.'
    )
    voice_id = models.CharField(max_length=64, blank=True, help_text='ElevenLabs voice ID.')
    llm_model = models.CharField(
        max_length=64, blank=True, help_text='Model name in ElevenLabs. Empty = platform default.'
    )
    transfer_phone = models.CharField(
        max_length=16,
        blank=True,
        validators=[phone_validator],
        help_text='A person who takes over difficult calls. Empty = no transfer.',
    )
    tools = models.ManyToManyField(
        'Tool', blank=True, related_name='agents', help_text='Tools this agent may use.'
    )
    encrypted_gateway_token = models.TextField(blank=True, editable=False)
    # Set by services/elevenlabs.py when the agent is published.
    provider_agent_id = models.CharField(max_length=100, blank=True, editable=False)
    provider_secret_id = models.CharField(max_length=100, blank=True, editable=False)
    published_at = models.DateTimeField(null=True, editable=False)
    published_fingerprint = models.CharField(max_length=64, blank=True, editable=False)
    max_call_minutes = models.PositiveSmallIntegerField(
        default=10, validators=[MinValueValidator(1), MaxValueValidator(60)]
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['business__name', 'name']
        constraints = [
            models.UniqueConstraint(fields=['business', 'name'], name='unique_agent_per_business'),
        ]

    def __str__(self):
        return f'{self.name} - {self.business}'

    def get_gateway_token(self):
        """Secret that the voice provider must send when this agent uses a tool."""
        if not self.encrypted_gateway_token:
            self.encrypted_gateway_token = crypto.encrypt(secrets.token_urlsafe(32))
            self.save(update_fields=['encrypted_gateway_token'])
        return crypto.decrypt(self.encrypted_gateway_token)

    def available_tools(self):
        """Active tools of this agent's own business only."""
        return self.tools.filter(
            is_active=True,
            connection__is_active=True,
            connection__business=self.business_id,
        ).select_related('connection')


class Knowledge(models.Model):
    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name='knowledge')
    title = models.CharField(max_length=160)
    content = models.TextField()
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['title']
        verbose_name_plural = 'knowledge'
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'title'], name='unique_knowledge_title_per_business'
            ),
        ]

    def __str__(self):
        return self.title


class ApiConnection(models.Model):
    class AuthType(models.TextChoices):
        NONE = 'none', 'No login'
        API_KEY = 'api_key', 'API key in a header'
        BEARER = 'bearer', 'Bearer token'
        BASIC = 'basic', 'Username and password'

    business = models.ForeignKey(Business, on_delete=models.CASCADE, related_name='connections')
    name = models.CharField(max_length=120, help_text='For example: Shopify, clinic booking.')
    base_url = models.CharField(
        'base URL',
        max_length=300,
        validators=[validate_base_url],
        help_text='For example: https://api.example.com/v1',
    )
    auth_type = models.CharField(
        'login type', max_length=20, choices=AuthType.choices, default=AuthType.NONE
    )
    header_name = models.CharField(
        max_length=60,
        default='X-API-Key',
        validators=[header_validator],
        help_text='Used only for "API key in a header".',
    )
    username = models.CharField(
        max_length=150, blank=True, help_text='Used only for "Username and password".'
    )
    encrypted_secret = models.TextField(blank=True, editable=False)
    timeout_seconds = models.PositiveSmallIntegerField(
        default=8,
        validators=[MinValueValidator(1), MaxValueValidator(20)],
        help_text='The caller waits during this time, so keep it short.',
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['business__name', 'name']
        verbose_name = 'API connection'
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'name'], name='unique_connection_per_business'
            ),
        ]

    def __str__(self):
        return f'{self.name} - {self.business}'

    @property
    def has_secret(self):
        return bool(self.encrypted_secret)

    def set_secret(self, value):
        self.encrypted_secret = crypto.encrypt(value) if value else ''

    def get_secret(self):
        return crypto.decrypt(self.encrypted_secret) if self.encrypted_secret else ''


class Tool(models.Model):
    class Method(models.TextChoices):
        GET = 'GET'
        POST = 'POST'
        PUT = 'PUT'
        PATCH = 'PATCH'
        DELETE = 'DELETE'

    connection = models.ForeignKey(ApiConnection, on_delete=models.CASCADE, related_name='tools')
    name = models.CharField(
        max_length=60, validators=[identifier_validator], help_text='For example: order_status'
    )
    description = models.TextField(
        help_text='Tell the agent when to use this tool and what it must ask the caller first.'
    )
    method = models.CharField(max_length=6, choices=Method.choices, default=Method.GET)
    path = models.CharField(
        max_length=300,
        validators=[validate_path],
        help_text='Added after the base URL. Example: /orders/{order_number}',
    )
    response_fields = models.TextField(
        blank=True,
        validators=[validate_response_fields],
        help_text=(
            'Fields of the API answer the agent may see, one per line. Example: order.status. '
            'Empty = the agent only learns whether the call succeeded.'
        ),
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['connection__business__name', 'name']
        constraints = [
            models.UniqueConstraint(
                fields=['connection', 'name'], name='unique_tool_per_connection'
            ),
        ]

    def __str__(self):
        return f'{self.name} - {self.connection.business}'

    def clean(self):
        # An agent finds tools by name, so names must be unique in the whole business.
        if self.connection_id and self.name:
            same_name = Tool.objects.filter(
                name=self.name, connection__business=self.connection.business_id
            ).exclude(pk=self.pk)
            if same_name.exists():
                raise ValidationError({'name': 'This business already has a tool with this name.'})

    @property
    def path_placeholders(self):
        return set(PLACEHOLDER.findall(self.path))

    @property
    def response_field_list(self):
        return self.response_fields.split()


class ToolParameter(models.Model):
    class Source(models.TextChoices):
        CALLER = 'caller', 'Agent asks the caller'
        CALLER_PHONE = 'caller_phone', "Caller's phone number (automatic)"
        FIXED = 'fixed', 'Fixed value'

    class DataType(models.TextChoices):
        STRING = 'string', 'Text'
        INTEGER = 'integer', 'Whole number'
        NUMBER = 'number', 'Decimal number'
        BOOLEAN = 'boolean', 'Yes / no'

    class Location(models.TextChoices):
        BODY = 'body', 'JSON body'
        QUERY = 'query', 'After ? in the URL'
        PATH = 'path', 'Inside the path'

    tool = models.ForeignKey(Tool, on_delete=models.CASCADE, related_name='parameters')
    name = models.CharField(max_length=60, validators=[identifier_validator])
    api_name = models.CharField(
        'name in the API',
        max_length=100,
        blank=True,
        help_text='Only if the API uses another name, for example orderNumber.',
    )
    source = models.CharField(max_length=20, choices=Source.choices, default=Source.CALLER)
    description = models.CharField(
        max_length=300, blank=True, help_text='Explain to the agent what this value is.'
    )
    fixed_value = models.CharField(max_length=300, blank=True, help_text='Not for secrets.')
    data_type = models.CharField(max_length=10, choices=DataType.choices, default=DataType.STRING)
    location = models.CharField(max_length=10, choices=Location.choices, default=Location.BODY)
    required = models.BooleanField(default=True)

    class Meta:
        ordering = ['id']
        constraints = [
            models.UniqueConstraint(fields=['tool', 'name'], name='unique_parameter_per_tool'),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        if self.source == self.Source.CALLER and not self.description:
            raise ValidationError({'description': 'Explain what the agent should ask for.'})
        if self.source == self.Source.FIXED and not self.fixed_value:
            raise ValidationError({'fixed_value': 'Enter the fixed value.'})
        if self.location == self.Location.PATH and not self.required:
            raise ValidationError({'required': 'A value inside the path is always required.'})


class PublishedTool(models.Model):
    """Which ElevenLabs tool belongs to which tool of an agent."""

    agent = models.ForeignKey(Agent, on_delete=models.CASCADE, related_name='published_tools')
    # Kept when the tool is deleted here, so it can still be removed in ElevenLabs.
    tool = models.ForeignKey(Tool, on_delete=models.SET_NULL, null=True, related_name='+')
    provider_tool_id = models.CharField(max_length=100)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['agent', 'tool'], name='unique_published_tool'),
        ]

    def __str__(self):
        return self.provider_tool_id


class ProviderWebhook(models.Model):
    """The ElevenLabs webhook that reports finished calls to this server."""

    url = models.CharField(max_length=300, unique=True)
    provider_webhook_id = models.CharField(max_length=100)
    encrypted_secret = models.TextField()

    def __str__(self):
        return self.url

    def set_secret(self, value):
        self.encrypted_secret = crypto.encrypt(value)

    def get_secret(self):
        return crypto.decrypt(self.encrypted_secret)


class PhoneNumber(models.Model):
    phone_number = models.CharField(
        max_length=16, unique=True, validators=[phone_validator],
        help_text='The Twilio number, for example +15125550101.',
    )
    label = models.CharField(max_length=120, blank=True, help_text='For example: FreshCart main line.')
    agent = models.ForeignKey(
        Agent, on_delete=models.SET_NULL, null=True, blank=True, related_name='phone_numbers',
        help_text='Who answers this number.',
    )
    twilio_account_sid = models.CharField(
        'Twilio Account SID', max_length=34, validators=[twilio_sid_validator]
    )
    encrypted_twilio_token = models.TextField(blank=True, editable=False)
    provider_phone_id = models.CharField(max_length=100, blank=True, editable=False)
    connected_agent_id = models.CharField(max_length=100, blank=True, editable=False)
    connected_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        ordering = ['phone_number']

    def __str__(self):
        return self.phone_number

    def set_twilio_token(self, value):
        self.encrypted_twilio_token = crypto.encrypt(value) if value else ''

    def get_twilio_token(self):
        return crypto.decrypt(self.encrypted_twilio_token) if self.encrypted_twilio_token else ''


class Call(models.Model):
    """One finished conversation, saved from the ElevenLabs webhook."""

    conversation_id = models.CharField(max_length=100, unique=True)
    agent = models.ForeignKey(Agent, on_delete=models.SET_NULL, null=True, related_name='calls')
    direction = models.CharField(max_length=20, blank=True)
    caller_phone = models.CharField(max_length=32, blank=True)
    started_at = models.DateTimeField(null=True, db_index=True)
    duration_seconds = models.PositiveIntegerField(default=0)
    result = models.CharField(max_length=20, blank=True, help_text="ElevenLabs' own opinion.")
    title = models.CharField(max_length=200, blank=True)
    summary = models.TextField(blank=True)
    transcript = models.TextField(blank=True)
    end_reason = models.CharField(max_length=200, blank=True)
    cost_usd = models.DecimalField('cost (USD)', max_digits=10, decimal_places=4, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-started_at', '-created_at']

    def __str__(self):
        return self.title or self.conversation_id


class ToolCall(models.Model):
    """One use of a tool. Never contains secrets or full caller details."""

    class Outcome(models.TextChoices):
        SUCCESS = 'success', 'Success'
        MISSING_INFORMATION = 'missing_information', 'Missing information'
        NOT_FOUND = 'not_found', 'Not found'
        REJECTED = 'rejected', 'Rejected by the API'
        UNAVAILABLE = 'unavailable', 'API not available'
        UNCERTAIN = 'uncertain', 'Unknown if completed - check it'
        UNKNOWN_TOOL = 'unknown_tool', 'Tool not available to agent'

    agent = models.ForeignKey(Agent, on_delete=models.SET_NULL, null=True, related_name='tool_calls')
    tool = models.ForeignKey(Tool, on_delete=models.SET_NULL, null=True, related_name='calls')
    tool_name = models.CharField(max_length=60)
    conversation_id = models.CharField(max_length=100, blank=True, db_index=True)
    is_test = models.BooleanField('test', default=False)
    outcome = models.CharField(max_length=30, choices=Outcome.choices)
    http_status = models.PositiveSmallIntegerField('HTTP status', null=True)
    detail = models.CharField(max_length=200, blank=True)
    arguments = models.JSONField('arguments (hidden)', default=dict)
    duration_ms = models.PositiveIntegerField('duration (ms)', default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.tool_name} - {self.get_outcome_display()}'
