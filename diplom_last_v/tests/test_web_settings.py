import csv
from datetime import timedelta
import io
import time

import pytest
from app.webapp import product, product_store as store
from test_web_product import BrowserClient, signed_in


def test_settings_are_shared_but_keep_role_specific_access(signed_in):
    coach, athlete, _, _ = signed_in
    for client in (coach, athlete):
        page = client.get('/settings')
        assert page.status_code == 200 and '<h1>Настройки</h1>' in page.text
        assert 'id="appearance-settings"' in page.text and 'value="system" data-theme-option' in page.text
        assert 'id="password-settings"' in page.text and 'id="sessions-settings"' in page.text
        assert 'id="data-settings"' in page.text
        assert 'Мой профиль' not in page.text
        assert client.get('/account').url.path == '/settings'
    assert coach.get('/profile').url.path == '/settings'
    assert athlete.get('/profile').status_code == 403
    assert 'action="/profile"' in coach.get('/settings').text
    assert 'action="/profile"' not in athlete.get('/settings').text
    assert 'id="subscription"' in coach.get('/settings').text
    assert 'href="/subscription"' not in athlete.get('/settings').text
    with BrowserClient(product.app, base_url='http://localhost') as visitor:
        for path in ('/settings', '/settings/journal.csv'):
            assert visitor.get(path).url.path == '/login'
        assert visitor.post('/settings/sessions/close').url.path == '/login'


@pytest.mark.parametrize('role', ['coach', 'athlete'])
def test_closing_sessions_preserves_current_session_and_other_accounts(signed_in, role):
    coach, athlete, _, _ = signed_in
    client, other = (coach, athlete) if role == 'coach' else (athlete, coach)
    account_id = 1 if role == 'coach' else 2
    token = client.cookies.get(product.COOKIE)
    with BrowserClient(product.app, base_url='http://localhost') as second:
        second.post('/login', data={'login':role+'-test', 'password':'test-'+role+'-passphrase', 'role':role})
        with store.connection() as db, store.write(db):
            db.execute('INSERT INTO access_sessions VALUES (%s,%s,%s)', ('expired-test-session',account_id,int(time.time())-10))
            password = db.execute('SELECT password_hash FROM accounts WHERE id=%s',(account_id,)).fetchone()['password_hash']
        assert client.get('/settings').context['other_sessions'] == 1
        assert client.post('/settings/sessions/close',data={'csrf':'invalid'}).status_code == 403
        assert second.get('/settings').url.path != '/login'
        page = client.post('/settings/sessions/close')
        assert page.url.path == '/settings' and page.context['other_sessions'] == 0
        assert 'Другие входы в аккаунт завершены.' in page.text
        assert token not in page.text and password not in page.text
        assert client.cookies.get(product.COOKIE) == token
        assert second.get('/settings').url.path == '/login'
        assert other.get('/settings').url.path != '/login'
        with store.connection() as db:
            assert db.execute('SELECT password_hash FROM accounts WHERE id=%s',(account_id,)).fetchone()['password_hash'] == password


def test_settings_export_is_scoped_and_contains_thirty_days_without_credentials(signed_in):
    coach, athlete, profile, today = signed_in
    coach.post('/athletes',data={'name':'Второй Спортсмен','sport':'Плавание','goal':'Техника'})
    with BrowserClient(product.app,base_url='http://localhost') as outsider:
        outsider.post('/register',data={'name':'Другой Тренер','login':'export-other','password':'export-test-passphrase'})
        outsider.post('/athletes',data={'name':'Чужой Спортсмен','sport':'Бег','goal':'5 км'})
        with store.connection() as db,store.write(db):
            for athlete_id,title,offset in [(1,'Граница 30 дней',-29),(1,'Старая запись',-30),(1,'Будущая запись',1),(2,'Тренировка второго',0),(3,'Чужая тренировка',0)]:
                db.execute("INSERT INTO workout_logs (athlete_id,date,title,status,rpe) VALUES (%s,%s,%s,'Выполнено',3)",
                           (athlete_id,str(today+timedelta(days=offset)),title))
        athlete.post(profile+'/journal',data={'day':str(today),'title':'=1+1','status':'Выполнено','rpe':3,'notes':'@formula'})
        downloads = [client.get('/settings/journal.csv?athlete_id=3&account_id=3') for client in (coach,athlete,outsider)]
    for response in downloads:
        assert response.status_code == 200
        assert 'attachment;' in response.headers['content-disposition']
        assert response.headers['cache-control'] == 'no-store'
        assert 'password_hash' not in response.text and 'token_hash' not in response.text
    team_rows, own_rows, other_rows = [list(csv.DictReader(io.StringIO(r.content.decode('utf-8-sig')),delimiter=';')) for r in downloads]
    for rows in (team_rows,own_rows):
        assert any(row['Название'] == 'Граница 30 дней' for row in rows)
        assert not any(row['Название'] in ('Старая запись','Будущая запись','Чужая тренировка') for row in rows)
        assert any(row['Название'] == "'=1+1" and row['Заметки'] == "'@formula" for row in rows)
        assert any(row['Тип'] == 'Самочувствие' for row in rows)
    assert any(row['Название'] == 'Тренировка второго' for row in team_rows)
    assert not any(row['Название'] == 'Тренировка второго' for row in own_rows)
    assert {row['Название'] for row in other_rows} == {'Чужая тренировка'}
