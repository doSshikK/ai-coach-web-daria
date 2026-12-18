from unittest.mock import AsyncMock
import httpx
import pytest
from dotenv import dotenv_values
from fastapi.testclient import TestClient
from app.core import groq_api as api,llm_settings
from app.core.llm_settings import LLMSettings
from app.core.weekly import ModelUnavailable
from app.webapp import ai_setup as wizard

KEY='gsk_'+('fictional_key_'*4)


def test_new_groq_connections_default_to_the_reviewed_model(tmp_path,monkeypatch):
    monkeypatch.setattr(llm_settings,'ENV_PATH',tmp_path/'missing.env')
    monkeypatch.setenv('AI_COACH_LLM_PROVIDER','groq')
    monkeypatch.delenv('AI_COACH_GROQ_MODEL',raising=False)
    assert llm_settings.settings().model=='openai/gpt-oss-120b'

@pytest.mark.asyncio
async def test_request_authentication_and_json_schema(monkeypatch):
    def respond(request):
        import json
        assert str(request.url)==api.API_URL
        assert request.headers['Authorization']=='Bearer '+KEY
        body=json.loads(request.content)
        assert body['response_format']['json_schema']['strict'] is True
        assert body['model']=='openai/gpt-oss-20b'
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"summary":"Готово"}'}}]})
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(respond),**kwargs))
    result=await api.complete(LLMSettings('groq','openai/gpt-oss-20b',KEY),[{'role':'user','content':'Вымышленный пример'}],{'type':'object'})
    assert result=='{"summary":"Готово"}'

@pytest.mark.asyncio
async def test_bad_key_is_rejected_without_saving_response(monkeypatch):
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(lambda _:httpx.Response(401)),**kwargs))
    with pytest.raises(ModelUnavailable,match='отклонил ключ'):
        await api.probe(LLMSettings('groq','openai/gpt-oss-20b',KEY))


@pytest.mark.asyncio
async def test_json_generation_error_is_distinct_from_configuration_error(monkeypatch):
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(
        lambda _:httpx.Response(400,json={'error':{'code':'json_validate_failed'}})),**kwargs))
    with pytest.raises(api.StructuredResponseError):
        await api.complete(LLMSettings('groq','openai/gpt-oss-20b',KEY),[],{'type':'object'})


@pytest.mark.asyncio
@pytest.mark.parametrize('remaining,delay,expected_calls', [('12','2',3),('0','2',1),('12','60',3),('12','120',1)])
async def test_rate_limit_retry_is_bounded_and_respects_daily_quota(monkeypatch,remaining,delay,expected_calls):
    calls=[]
    def respond(request):
        calls.append(request)
        return httpx.Response(429,headers={'retry-after':delay,'x-ratelimit-remaining-requests':remaining})
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(respond),**kwargs))
    sleep=AsyncMock();monkeypatch.setattr(api.asyncio,'sleep',sleep)
    with pytest.raises(ModelUnavailable,match='ограничении запросов'):
        await api.complete(LLMSettings('groq','openai/gpt-oss-20b',KEY),[])
    assert len(calls)==expected_calls
    assert sleep.await_count==expected_calls-1


@pytest.mark.asyncio
async def test_generation_and_review_wait_for_token_window_instead_of_bursting(monkeypatch):
    calls=[]
    def respond(request):
        calls.append(request)
        return httpx.Response(200,headers={'x-ratelimit-remaining-tokens':'10',
            'x-ratelimit-limit-tokens':'8000','x-ratelimit-reset-tokens':'37.5s'},
            json={'choices':[{'message':{'content':'Готово'}}]})
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(respond),**kwargs))
    sleep=AsyncMock();monkeypatch.setattr(api.asyncio,'sleep',sleep)
    config=LLMSettings('groq','openai/gpt-oss-20b',KEY)
    await api.complete(config,[])
    await api.complete(config,[],max_tokens=1800)
    assert len(calls)==2 and sleep.await_count==1
    assert 37<=sleep.await_args.args[0]<=38


@pytest.mark.asyncio
async def test_daily_token_limit_does_not_retry_even_if_request_quota_remains(monkeypatch):
    def respond(request):
        return httpx.Response(429,headers={'retry-after':'3600','x-ratelimit-remaining-requests':'80'},
                              json={'error':{'message':'Rate limit reached on tokens per day (TPD)'}})
    real=httpx.AsyncClient
    monkeypatch.setattr(api.httpx,'AsyncClient',lambda **kwargs:real(transport=httpx.MockTransport(respond),**kwargs))
    sleep=AsyncMock();monkeypatch.setattr(api.asyncio,'sleep',sleep)
    with pytest.raises(ModelUnavailable):await api.complete(LLMSettings('groq','openai/gpt-oss-20b',KEY),[])
    sleep.assert_not_awaited()


def test_wizard_stores_secret_without_echoing_it(tmp_path,monkeypatch):
    target=tmp_path/'.env';target.write_text('UNRELATED=kept\n')
    monkeypatch.setattr(llm_settings,'ENV_PATH',target)
    monkeypatch.setattr(wizard,'probe',AsyncMock(return_value='Работает'))
    with TestClient(wizard.app,base_url='http://localhost') as client:
        assert client.get('/').status_code==403
        assert client.get('/start/invalid').status_code==403
        client.get('/start/'+wizard.ENTRY_TOKEN)
        assert client.post('/connect',data={'csrf':'wrong','api_key':KEY}).status_code==403
        response=client.post('/connect',data={'csrf':wizard.CSRF_TOKEN,'api_key':KEY})
        assert response.status_code==200 and 'Groq подключён' in response.text
        assert KEY not in response.text
    saved=dotenv_values(target)
    assert saved['UNRELATED']=='kept' and saved['GROQ_API_KEY']==KEY
    assert saved['AI_COACH_LLM_PROVIDER']=='groq' and saved['GROQ_VERIFIED_AT']
    assert target.stat().st_mode & 0o777==0o600


def test_wizard_keeps_local_mode_if_api_check_fails(tmp_path,monkeypatch):
    target=tmp_path/'.env';target.write_text("AI_COACH_LLM_PROVIDER='ollama'\n")
    monkeypatch.setattr(llm_settings,'ENV_PATH',target)
    monkeypatch.setattr(wizard,'probe',AsyncMock(side_effect=ModelUnavailable('Проверка не прошла')))
    with TestClient(wizard.app,base_url='http://localhost') as client:
        client.get('/start/'+wizard.ENTRY_TOKEN)
        response=client.post('/connect',data={'csrf':wizard.CSRF_TOKEN,'api_key':KEY})
        assert response.status_code==502 and KEY not in response.text
    assert dotenv_values(target)['AI_COACH_LLM_PROVIDER']=='ollama'


def test_failed_key_replacement_preserves_the_working_connection(tmp_path,monkeypatch):
    target=tmp_path/'.env';target.write_text(f"AI_COACH_LLM_PROVIDER='groq'\nGROQ_API_KEY='{KEY}'\n")
    monkeypatch.delenv('AI_COACH_LLM_PROVIDER',raising=False)
    monkeypatch.setattr(llm_settings,'ENV_PATH',target)
    monkeypatch.setattr(wizard,'probe',AsyncMock(side_effect=ModelUnavailable('Новый ключ отклонён')))
    new_key='gsk_'+('invalid_candidate_'*3)
    with TestClient(wizard.app,base_url='http://localhost') as client:
        client.get('/start/'+wizard.ENTRY_TOKEN)
        response=client.post('/connect',data={'csrf':wizard.CSRF_TOKEN,'api_key':new_key})
        assert response.status_code==502
    assert dotenv_values(target)['GROQ_API_KEY']==KEY
