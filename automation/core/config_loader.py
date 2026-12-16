from pathlib import Path
import os, yaml
from dotenv import dotenv_values
ROOT = Path(__file__).resolve().parents[2]
def load():
    configs = [yaml.safe_load((ROOT/'automation/config'/name).read_text()) for name in ('models.yaml','settings.yaml')]
    key = os.getenv('GEMINI_API_KEY') or dotenv_values(ROOT/'.env').get('GEMINI_API_KEY')
    if not key: raise ValueError('Missing GEMINI_API_KEY')
    return *configs, key
