from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from platform_core.demo_data import BUSINESSES
from platform_core.models import Agent, ApiConnection, Business, Knowledge, Tool, ToolParameter
from platform_core.validators import validate_base_url


class Command(BaseCommand):
    help = 'Create the demo businesses. Existing records keep the changes made in the admin panel.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--api-url', default='http://127.0.0.1:8000',
            help='Address of the testing API, for example https://api.example.com',
        )

    @transaction.atomic
    def handle(self, *args, api_url, **options):
        api_url = api_url.rstrip('/')
        try:
            validate_base_url(api_url)
        except ValidationError as exc:
            raise CommandError(f'--api-url: {" ".join(exc.messages)}') from exc
        for data in BUSINESSES:
            self.create(data, api_url)
            self.stdout.write(self.style.SUCCESS(
                f"Demo ready: {data['business']['name']}, agent {data['agent']['name']}."
            ))

    def create(self, data, api_url):
        business, _ = Business.objects.get_or_create(
            name=data['business']['name'], defaults=data['business']
        )
        agent, _ = Agent.objects.get_or_create(
            business=business, name=data['agent']['name'], defaults=data['agent']
        )
        for title, content in data['knowledge'].items():
            Knowledge.objects.get_or_create(
                business=business, title=title, defaults={'content': content}
            )
        connection, _ = ApiConnection.objects.get_or_create(
            business=business, name=data['connection']['name'],
            defaults={**data['connection'], 'base_url': api_url},
        )
        for values in data['tools']:
            fields = {key: value for key, value in values.items() if key != 'parameters'}
            tool, created = Tool.objects.get_or_create(
                connection=connection, name=values['name'], defaults=fields
            )
            if created:
                for parameter in values['parameters']:
                    ToolParameter.objects.create(tool=tool, **parameter)
                agent.tools.add(tool)
