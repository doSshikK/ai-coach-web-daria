"""Groq API со структурированным ответом и проверкой TLS."""
import asyncio
import httpx
from app.core.llm_settings import LLMSettings
from app.core.weekly import ModelUnavailable

API_URL='https://api.groq.com/openai/v1/chat/completions'


class StructuredResponseError(ModelUnavailable):
    """The provider rejected the generated JSON, rather than the request configuration."""


def normalize_api_key(value: str) -> str:
    value=value.strip()
    if not value.startswith('gsk_') or not 24<=len(value)<=8192 or any(c.isspace() for c in value):
        raise ValueError('Вставьте API Key из консоли Groq; он начинается с gsk_.')
    return value


async def complete(config: LLMSettings,messages:list,schema:dict|None=None, *, max_tokens:int|None=None) -> str:
    try: key=normalize_api_key(config.api_key)
    except ValueError as error:raise ModelUnavailable(str(error)) from error
    body={'model':config.model,'messages':messages,'stream':False,'temperature':0,
          'max_completion_tokens':max_tokens if max_tokens is not None else (5000 if schema else 256)}
    if config.model.startswith('openai/gpt-oss'):body['reasoning_effort']='low'
    if schema:
        body['response_format']={'type':'json_schema','json_schema':{'name':'coach_report','schema':schema,'strict':True}}
    try:
        async with httpx.AsyncClient(timeout=180,trust_env=False) as client:
            response=await client.post(API_URL,headers={'Authorization':'Bearer '+key},json=body)
            if response.status_code==429 and response.headers.get('x-ratelimit-remaining-requests')!='0':
                try: delay=float(response.headers.get('retry-after','0'))
                except ValueError:delay=0
                if 0<delay<=45:
                    await response.aclose()
                    await asyncio.sleep(delay+0.5)
                    response=await client.post(API_URL,headers={'Authorization':'Bearer '+key},json=body)
        if response.status_code in (401,403):raise ModelUnavailable('Groq отклонил ключ или доступ. Проверьте API Key в .env.')
        if response.status_code==429:raise ModelUnavailable('Groq сообщил об ограничении запросов или квоты. Повторите позже и проверьте лимиты аккаунта.')
        if response.status_code==400 and response.json().get('error',{}).get('code')=='json_validate_failed':
            raise StructuredResponseError('Groq не смог сформировать ответ по JSON-схеме.')
        if response.status_code!=200:raise ModelUnavailable(f'Groq вернул ошибку HTTP {response.status_code}. План не изменён.')
        content=response.json()['choices'][0]['message']['content']
        if not isinstance(content,str) or not content.strip():raise ModelUnavailable('Groq вернул пустой ответ.')
        return content
    except httpx.HTTPError as error:
        raise ModelUnavailable('Не удалось соединиться с Groq. Проверьте интернет и повторите запрос.') from error
    except (KeyError,ValueError,TypeError) as error:
        raise ModelUnavailable('Groq вернул ответ неожиданного формата.') from error


async def probe(config: LLMSettings) -> str:
    return await complete(config,[{'role':'user','content':'Привет! Ответь одним словом: Работает.'}])
