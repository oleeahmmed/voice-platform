from django import forms
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet

from .models import Agent, ApiConnection, PhoneNumber, Tool, ToolParameter


class AgentForm(forms.ModelForm):
    class Meta:
        model = Agent
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if 'tools' in self.fields:
            self.fields['tools'].queryset = Tool.objects.select_related('connection__business')

    def clean(self):
        data = super().clean()
        business = data.get('business')
        if business:
            foreign = [
                tool.name for tool in data.get('tools') or []
                if tool.connection.business_id != business.pk
            ]
            if foreign:
                self.add_error('tools', f'These belong to another business: {", ".join(foreign)}')
        return data


class ApiConnectionForm(forms.ModelForm):
    new_secret = forms.CharField(
        label='API key, token or password',
        required=False,
        strip=True,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Saved encrypted and never shown again. Leave empty to keep the saved one.',
    )

    class Meta:
        model = ApiConnection
        fields = '__all__'

    def clean(self):
        data = super().clean()
        auth_type = data.get('auth_type')
        needs_secret = auth_type and auth_type != ApiConnection.AuthType.NONE
        if needs_secret and not data.get('new_secret') and not self.instance.has_secret:
            self.add_error('new_secret', 'This login type needs a key, token or password.')
        if auth_type == ApiConnection.AuthType.BASIC and not data.get('username'):
            self.add_error('username', 'Enter the username.')
        return data

    def save(self, commit=True):
        if self.cleaned_data['auth_type'] == ApiConnection.AuthType.NONE:
            self.instance.set_secret('')
        elif self.cleaned_data['new_secret']:
            self.instance.set_secret(self.cleaned_data['new_secret'])
        return super().save(commit)


class PhoneNumberForm(forms.ModelForm):
    new_token = forms.CharField(
        label='Twilio Auth Token',
        required=False,
        widget=forms.PasswordInput(attrs={'autocomplete': 'new-password'}),
        help_text='Saved encrypted and never shown again. Leave empty to keep the saved one.',
    )

    class Meta:
        model = PhoneNumber
        fields = '__all__'

    def clean_new_token(self):
        token = self.cleaned_data['new_token']
        if not token and not self.instance.encrypted_twilio_token:
            raise ValidationError('Enter the Auth Token.')
        return token

    def save(self, commit=True):
        if self.cleaned_data['new_token']:
            self.instance.set_twilio_token(self.cleaned_data['new_token'])
        if self.cleaned_data['new_token'] or 'twilio_account_sid' in self.changed_data:
            self.instance.set_provider_key('')  # Bland must get the new login.
        return super().save(commit)


class ToolParameterFormSet(BaseInlineFormSet):
    """Check that the parameters fit the method and path of the tool."""

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rows = [
            form.cleaned_data for form in self.forms
            if form.cleaned_data and not form.cleaned_data.get('DELETE')
        ]
        locations = ToolParameter.Location
        in_path = {row['name'] for row in rows if row['location'] == locations.PATH}
        if in_path != self.instance.path_placeholders:
            raise ValidationError(
                'Every {placeholder} in the path needs one parameter with the same name '
                'and location "Inside the path", and the other way round.'
            )
        has_body = any(row['location'] == locations.BODY for row in rows)
        if has_body and self.instance.method == Tool.Method.GET:
            raise ValidationError('GET has no JSON body. Use "After ? in the URL" instead.')


class ToolTestForm(forms.Form):
    """One input per value the agent would collect, plus a confirmation when needed."""

    # The browser must not block Preview because the Run confirmation is empty.
    use_required_attribute = False

    def __init__(self, *args, tool, action='', **kwargs):
        super().__init__(*args, **kwargs)
        self.parameters = list(tool.parameters.all())
        sources, types = ToolParameter.Source, ToolParameter.DataType
        for parameter in self.parameters:
            if parameter.source != sources.CALLER:
                continue
            options = {
                'label': parameter.name,
                'required': parameter.required,
                'help_text': parameter.description,
            }
            if parameter.data_type == types.BOOLEAN:
                field = forms.ChoiceField(
                    choices=[('', '---'), ('true', 'Yes'), ('false', 'No')], **options
                )
            else:
                field = forms.CharField(**options)
            self.fields[f'value_{parameter.name}'] = field
        if any(parameter.source == sources.CALLER_PHONE for parameter in self.parameters):
            self.fields['caller_phone'] = forms.CharField(
                label="Caller's phone", help_text='Pretend the call comes from this number.'
            )
        if tool.method != Tool.Method.GET:
            self.fields['confirm'] = forms.BooleanField(
                label='I understand',
                required=action == 'run',
                help_text=(
                    f'{tool.method} may really create or change something '
                    "in the client's system. Needed for Run only."
                ),
            )

    def arguments(self):
        return {
            parameter.name: self.cleaned_data[f'value_{parameter.name}']
            for parameter in self.parameters
            if f'value_{parameter.name}' in self.cleaned_data
        }
