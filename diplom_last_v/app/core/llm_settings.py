"""Настройки модели и атомарная запись секретов только в корневой .env."""
from dataclasses import dataclass
import os
from pathlib import Path
import re
import tempfile

from dotenv import dotenv_values

ENV_PATH=Path(__file__).resolve().parents[3]/'.env'
DEFAULT_GROQ_MODEL='openai/gpt-oss-120b'
GROQ_BACKUP_MODELS = {DEFAULT_GROQ_MODEL: 'openai/gpt-oss-20b'}


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    api_key: str=''


def settings() -> LLMSettings:
    values={**dotenv_values(ENV_PATH),**os.environ}
    provider=values.get('AI_COACH_LLM_PROVIDER') or 'ollama'
    if provider not in ('ollama','groq'):
        raise ValueError('AI_COACH_LLM_PROVIDER должен быть ollama или groq.')
    return LLMSettings(provider=provider,
        model=(values.get('AI_COACH_GROQ_MODEL') or DEFAULT_GROQ_MODEL) if provider=='groq'
              else (values.get('OLLAMA_COACH_MODEL') or 'qwen3:8b'),
        api_key=values.get('GROQ_API_KEY') or '')


def model_label() -> str:
    return settings().model


def save_env(updates: dict[str,str]) -> None:
    """Остальные настройки и комментарии сохраняются; весь набор меняется за один rename."""
    text=ENV_PATH.read_text() if ENV_PATH.exists() else ''
    for key,value in updates.items():
        if not re.fullmatch(r'[A-Z][A-Z0-9_]*',key) or any(char in value for char in ('\n','\r',"'")):
            raise ValueError('Некорректное значение настройки.')
        line=f"{key}='{value}'"
        pattern=rf'^(?:export\s+)?{re.escape(key)}\s*=.*$'
        if re.search(pattern,text,flags=re.M):
            text=re.sub(pattern,lambda _:line,text,flags=re.M)
        else:
            text=text.rstrip('\n')+'\n'+line+'\n'
    descriptor,name=tempfile.mkstemp(prefix='.env-',dir=ENV_PATH.parent)
    try:
        os.fchmod(descriptor,0o600)
        with os.fdopen(descriptor,'w') as output:
            output.write(text)
            output.flush();os.fsync(output.fileno())
        os.replace(name,ENV_PATH)
    finally:
        if os.path.exists(name):os.unlink(name)
