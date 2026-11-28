"""Store the project's Gemini review key in its ignored local directory."""
from getpass import getpass
import os
from pathlib import Path
import sys
from tempfile import mkstemp

KEY_FILE = Path(__file__).resolve().parents[1] / '.local' / 'gemini-key.txt'


def review_key(value):
    key = value.strip()
    if key and (not key.isascii() or not key.isprintable() or any(char.isspace() for char in key)):
        raise ValueError('Gemini API 키는 공백 없이 한 줄로 입력해 주세요.')
    return key


def load_review_key():
    if key := review_key(os.environ.get('GEMINI_FREE_API_KEY', '')):
        return key
    try:
        return review_key(KEY_FILE.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return ''


def save_review_key():
    if not sys.stdin.isatty():
        raise ValueError('Gemini 키 등록은 PowerShell에서 대화형으로 실행해 주세요.')
    key = review_key(getpass('Free Gemini API key: '))
    if not key:
        raise ValueError('API 키 하나를 입력해 주세요.')
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    descriptor, filename = mkstemp(dir=KEY_FILE.parent)
    draft = Path(filename)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
            file.write(key + '\n')
        draft.replace(KEY_FILE)
    finally:
        draft.unlink(missing_ok=True)
    print('프로젝트의 .local/gemini-key.txt에 저장했습니다.')
