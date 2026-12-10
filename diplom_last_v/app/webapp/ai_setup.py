"""Временное локальное окно ввода ключа Groq. Сам ключ никогда не возвращается браузеру."""
from datetime import datetime,timezone
import hashlib
from pathlib import Path
import secrets
import time

from fastapi import FastAPI, Form, Request, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.groq_api import normalize_api_key,probe
from app.core.llm_settings import LLMSettings,settings,save_env,DEFAULT_GROQ_MODEL
from app.core.weekly import ModelUnavailable

ENTRY_TOKEN=secrets.token_urlsafe(32)
SESSION_TOKEN=secrets.token_urlsafe(32)
CSRF_TOKEN=secrets.token_urlsafe(32)
STARTED=time.monotonic()
COOKIE='aicoach_groq_setup'
HERE=Path(__file__).parent
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost'])
app.mount('/static',StaticFiles(directory=HERE/'static/product'),name='static')
templates=Jinja2Templates(directory=HERE/'product_templates')
templates.env.globals['asset_versions']={name:hashlib.sha256((HERE/'static/product'/name).read_bytes()).hexdigest()[:12] for name in ('product.css','product.js')}


def authorized(request):
    token=request.cookies.get(COOKIE,'')
    if time.monotonic()-STARTED>3600 or not token.isascii() or not secrets.compare_digest(token,SESSION_TOKEN):
        raise HTTPException(403,'Окно подключения закрыто или устарело. Запустите Подключить ИИ.command заново.')


def page(request,status=200,message='',success=False):
    return templates.TemplateResponse(request=request,name='ai_setup.html',status_code=status,
        context={'account':None,'notice':None,'csrf':CSRF_TOKEN,'message':message,'success':success,
                 'model':settings().model if settings().provider=='groq' else DEFAULT_GROQ_MODEL,
                 'has_key':bool(settings().api_key)})


@app.middleware('http')
async def protect(request,call_next):
    response=await call_next(request)
    response.headers['Cache-Control']='no-store'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    return response


@app.get('/start/{token}')
def start(request:Request,token:str):
    if not token.isascii() or not secrets.compare_digest(token,ENTRY_TOKEN):raise HTTPException(403)
    response=RedirectResponse('/',303)
    response.set_cookie(COOKIE,SESSION_TOKEN,httponly=True,samesite='strict',max_age=3600)
    return response


@app.get('/')
def index(request:Request):
    authorized(request)
    return page(request)


@app.post('/connect')
async def connect(request:Request,csrf:str=Form(),api_key:str=Form(''),model:str=Form(DEFAULT_GROQ_MODEL)):
    authorized(request)
    if not csrf.isascii() or not secrets.compare_digest(csrf,CSRF_TOKEN):raise HTTPException(403)
    if len(model)>100 or not model or any(c.isspace() for c in model) or any(c in model for c in ('\n','\r',"'")):
        return page(request,422,'Проверьте название модели Groq.')
    try:
        key=normalize_api_key(api_key or settings().api_key)
    except ValueError as error:
        return page(request,422,str(error))
    # Переключаем приложение на облачную модель только после успешного ответа API.
    previous=settings()
    if previous.provider!='groq':save_env({'GROQ_API_KEY':key})
    try:
        reply=await probe(LLMSettings(provider='groq',model=model,api_key=key))
    except ModelUnavailable as error:
        return page(request,502,('Прежний ключ оставлен активным. ' if previous.provider=='groq' else 'Ключ сохранён в .env. ')+str(error))
    save_env({'GROQ_API_KEY':key,'AI_COACH_LLM_PROVIDER':'groq','AI_COACH_GROQ_MODEL':model,
              'GROQ_VERIFIED_AT':datetime.now(timezone.utc).isoformat()})
    return page(request,message='Groq ответил на тестовый запрос. Настройки сохранены, ИИ-помощник переключён на Groq.',success=True)
