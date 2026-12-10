"""Веб-тесты используют изолированные схемы отдельной PostgreSQL-базы."""
import os
from pathlib import Path
import uuid

from dotenv import dotenv_values
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest
from unittest.mock import AsyncMock


@pytest.fixture(autouse=True)
def isolated_method_reviewer(monkeypatch):
    """Existing unit tests isolate both model calls; review-specific tests replace this mock."""
    from app.core import coach_agent as agent
    reviewer = AsyncMock(return_value=agent.MethodReview(
        verdict='passed', checks=['Методика тестового примера проверена.'], issues=[], questions=[]))
    monkeypatch.setattr(agent, 'review_method', reviewer)
    return reviewer


@pytest.fixture(autouse=True)
def isolated_postgres(request, monkeypatch):
    monkeypatch.setenv('AI_COACH_LLM_PROVIDER','ollama')
    if not request.module.__name__.startswith(('test_web_', 'test_postgres_')):
        yield
        return
    values=dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    url=os.environ.get('AI_COACH_TEST_DATABASE_URL') or values.get('AI_COACH_TEST_DATABASE_URL')
    if not url:
        pytest.fail('Для веб-тестов нужен AI_COACH_TEST_DATABASE_URL отдельной PostgreSQL-базы.')
    info=conninfo_to_dict(url)
    if not info.get('dbname','').endswith('_test'):
        pytest.fail('Тестовая база должна оканчиваться на _test; рабочую базу тесты не изменяют.')
    schema='ai_coach_test_'+uuid.uuid4().hex
    with psycopg.connect(url,autocommit=True) as admin:
        admin.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        # URI is required by application configuration; preserve the secret without printing it.
        from urllib.parse import urlsplit,urlunsplit,parse_qsl,urlencode,quote
        parts=urlsplit(url)
        query=dict(parse_qsl(parts.query)); query['options']=f'-c search_path={schema}'
        test_url=urlunsplit((parts.scheme,parts.netloc,parts.path,urlencode(query,quote_via=quote),parts.fragment))
        monkeypatch.setenv('AI_COACH_DATABASE_URL',test_url)
        monkeypatch.setenv('AI_COACH_LLM_PROVIDER','ollama')
        try:
            yield
        finally:
            admin.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
