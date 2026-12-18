"""Groq API со структурированным ответом и проверкой TLS."""
import asyncio
from dataclasses import dataclass, field
import hashlib
import json
import re
from weakref import WeakKeyDictionary
import httpx
from app.core.llm_settings import LLMSettings
from app.core.weekly import ModelUnavailable

API_URL='https://api.groq.com/openai/v1/chat/completions'
_windows=WeakKeyDictionary()


@dataclass
class RateWindow:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    remaining: int | None = None
    limit: int | None = None
    reset_at: float = 0


def duration_seconds(value: str) -> float:
    """Groq reset headers use durations such as 37.59s or 1m2.5s."""
    if not value:return 0
    try:return max(0,float(value))
    except ValueError:pass
    pieces=re.findall(r'(\d+(?:\.\d+)?)(ms|h|m|s)',value)
    if ''.join(number+unit for number,unit in pieces)!=value:return 0
    return sum(float(number)*{'ms':.001,'s':1,'m':60,'h':3600}[unit] for number,unit in pieces)


def rate_window(config, key):
    loop=asyncio.get_running_loop()
    windows=_windows.setdefault(loop,{})
    return windows.setdefault((hashlib.sha256(key.encode()).digest(),config.model),RateWindow())


def observe_window(window,response):
    try:
        window.remaining=int(response.headers['x-ratelimit-remaining-tokens'])
        window.limit=int(response.headers['x-ratelimit-limit-tokens'])
        reset=duration_seconds(response.headers.get('x-ratelimit-reset-tokens',''))
        window.reset_at=asyncio.get_running_loop().time()+reset
    except (KeyError,ValueError):pass


def retry_delay(response):
    try:message=response.json().get('error',{}).get('message','').lower()
    except (ValueError,TypeError,AttributeError):message=''
    # Daily caps cannot be fixed by retrying inside a user's request.
    if response.headers.get('x-ratelimit-remaining-requests')=='0' or any(
        marker in message for marker in ('tokens per day','requests per day','(tpd)','(rpd)')):return 0
    delay=duration_seconds(response.headers.get('retry-after',''))
    reset=duration_seconds(response.headers.get('x-ratelimit-reset-tokens',''))
    if 0<reset<=60:delay=max(delay,reset)
    return delay+.5 if 0<delay<=60 else 0


class GroqRateLimited(ModelUnavailable):
    """Groq reported a request or token limit after the bounded wait."""


class StructuredResponseError(ModelUnavailable):
    """The provider rejected the generated JSON, rather than the request configuration."""


def normalize_api_key(value: str) -> str:
    value=value.strip()
    if not value.startswith('gsk_') or not 24<=len(value)<=8192 or any(c.isspace() for c in value):
        raise ValueError('Вставьте API Key из консоли Groq; он начинается с gsk_.')
    return value


async def complete(
    config: LLMSettings, messages: list, schema: dict | None = None, *,
    max_tokens: int | None = None, json_object: bool = False,
) -> str:
    try: key=normalize_api_key(config.api_key)
    except ValueError as error:raise ModelUnavailable(str(error)) from error
    body={'model':config.model,'messages':messages,'stream':False,'temperature':0,
          'max_completion_tokens':max_tokens if max_tokens is not None else (5000 if schema else 256)}
    if config.model.startswith('openai/gpt-oss'):body['reasoning_effort']='low'
    if json_object:
        body['response_format'] = {'type': 'json_object'}
    elif schema:
        body['response_format']={'type':'json_schema','json_schema':{'name':'coach_report','schema':schema,'strict':True}}
    try:
        window=rate_window(config,key)
        # Serialize requests for this key/model. In particular, do not burst the
        # generation and its mandatory method review into an exhausted minute.
        async with window.lock, httpx.AsyncClient(timeout=180,trust_env=False) as client:
            estimate=len(json.dumps(body,ensure_ascii=False,separators=(',',':')))//3+body['max_completion_tokens']//4
            wait=window.reset_at-asyncio.get_running_loop().time()
            if window.remaining is not None and window.remaining<min(window.limit or estimate,estimate) and 0<wait<=60:
                await asyncio.sleep(wait+.5)
            for attempt in range(3):
                response=await client.post(API_URL,headers={'Authorization':'Bearer '+key},json=body)
                observe_window(window,response)
                delay=retry_delay(response) if response.status_code==429 and attempt<2 else 0
                if delay:
                    await response.aclose()
                    await asyncio.sleep(delay)
                else:break
        if response.status_code in (401,403):raise ModelUnavailable('Groq отклонил ключ или доступ. Проверьте API Key в .env.')
        if response.status_code == 429:
            raise GroqRateLimited('Groq сообщил об ограничении запросов или квоты.')
        if response.status_code==400 and response.json().get('error',{}).get('code')=='json_validate_failed':
            raise StructuredResponseError('Groq не смог сформировать ответ по JSON-схеме.')
        if response.status_code!=200:raise ModelUnavailable(f'Groq вернул ошибку HTTP {response.status_code}. План не изменён.')
        choice = response.json()['choices'][0]
        if (schema or json_object) and choice.get('finish_reason') == 'length':
            raise StructuredResponseError('Сервис ИИ не уместил ответ в доступный объём.')
        content = choice['message']['content']
        if not isinstance(content,str) or not content.strip():raise ModelUnavailable('Groq вернул пустой ответ.')
        return content
    except httpx.HTTPError as error:
        raise ModelUnavailable('Не удалось соединиться с Groq. Проверьте интернет и повторите запрос.') from error
    except (KeyError,ValueError,TypeError) as error:
        raise ModelUnavailable('Groq вернул ответ неожиданного формата.') from error


async def probe(config: LLMSettings) -> str:
    return await complete(config,[{'role':'user','content':'Привет! Ответь одним словом: Работает.'}])
