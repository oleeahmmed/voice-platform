"""Create the .env file from .env.example, with fresh random secrets.

Run once: python setup_env.py
An existing .env is never overwritten.
"""

import secrets
from pathlib import Path

from cryptography.fernet import Fernet

BASE_DIR = Path(__file__).resolve().parent


def build_env(template):
    generated = {
        'SECRET_KEY': secrets.token_urlsafe(50),
        'ENCRYPTION_KEY': Fernet.generate_key().decode(),
    }
    lines = []
    for line in template.splitlines():
        name = line.split('=', 1)[0]
        lines.append(f'{name}={generated[name]}' if name in generated else line)
    # .env.example is shared with the main branch, which uses ElevenLabs.
    lines = [line for line in lines if not line.startswith('ELEVENLABS_API_KEY=')]
    lines += ['', '# From bland.ai.', 'BLAND_API_KEY=', 'BLAND_WEBHOOK_SECRET=']
    return '\n'.join(lines) + '\n'


def main():
    template = (BASE_DIR / '.env.example').read_text(encoding='utf-8')
    try:
        # Mode "x" fails when the file already exists.
        with open(BASE_DIR / '.env', 'x', encoding='utf-8') as env_file:
            env_file.write(build_env(template))
    except FileExistsError:
        print('.env already exists, nothing changed.')
    else:
        print('.env created.')


if __name__ == '__main__':
    main()
