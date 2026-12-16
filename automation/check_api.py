"""Check Gemini credentials, configuration, and content generation."""
import os
import sys
import time
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / '.env'
MODEL_FILE = ROOT / 'automation' / 'config' / 'models.yaml'


def main():
    print('=' * 52)
    print('GEMINI API HEALTH CHECK')
    print('=' * 52)
    api_key = ''
    try:
        if not ENV_FILE.is_file():
            raise ValueError('.env file not found in project root')
        load_dotenv(ENV_FILE)
        api_key = os.getenv('GEMINI_API_KEY', '').strip()
        if not api_key:
            raise ValueError('GEMINI_API_KEY is missing or empty')
        print('[PASS] API key configured')

        with MODEL_FILE.open(encoding='utf-8') as f:
            config = yaml.safe_load(f)
        model = config['primary_model']
        if not isinstance(model, str) or not model.strip():
            raise ValueError('primary_model must be a nonempty string')
        print('[PASS] Model configuration loaded')
        print(f'Model: {model}')

        client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60000))
        print('[INFO] Testing content generation...')
        start = time.perf_counter()
        response = client.models.generate_content(
            model=model,
            contents='Explain writer starvation in two concise sentences.'
        )
        elapsed = time.perf_counter() - start
        if not response.text or not response.text.strip():
            raise ValueError('API returned no text')
        print('[PASS] API authentication and content generation')
        print(f'Response time: {elapsed:.2f} seconds')
        print('\nGemini response:')
        print(response.text.replace(api_key, '[REDACTED]'))
        print('\nSTATUS: WORKING')
        return 0
    except errors.APIError as exc:
        code = getattr(exc, 'code', None)
        hints = {401: 'Check API credentials.', 403: 'Check API permissions.',
                 404: 'Check model availability.', 429: 'Check quota or rate limits.',
                 503: 'Model temporarily unavailable; try again later.'}
        print(f'[FAIL] API error: {code}')
        print(hints.get(code, 'Check API service and request configuration.'))
    except Exception as exc:
        message = str(exc)
        if api_key:
            message = message.replace(api_key, '[REDACTED]')
        print(f'[FAIL] {type(exc).__name__}: {message}')
    print('\nSTATUS: CHECK FAILED')
    return 1


if __name__ == '__main__':
    sys.exit(main())
