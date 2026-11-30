"""メール一覧: POST /internal/pop3/<tenant> (be) returns the POP3 messages not received yet."""
import base64
from email.message import EmailMessage

import pytest

from conftest import make_config
from app import create_app
from app.config import Server


def raw_mail(subject, body, attachment=None, html=None):
    m = EmailMessage()
    m['From'] = '山田 <yamada@example.com>'
    m['To'] = 'info@example.com'
    m['Subject'] = subject
    m['Date'] = 'Mon, 30 Nov 2026 10:00:00 +0900'
    m['Message-ID'] = f'<{subject}@example.com>'
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype='html')
    if attachment:
        m.add_attachment(attachment[1], maintype='application', subtype='pdf', filename=attachment[0])
    return m.as_bytes()


class FakePOP3:
    """Stands in for poplib.POP3_SSL: messages 1..n with UIDL u1..un."""
    mails = []
    logins = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port = host, port

    def user(self, name):
        FakePOP3.logins.append(name)

    def pass_(self, pw):
        if pw == 'wrong':
            import poplib
            raise poplib.error_proto(b'-ERR auth')

    def uidl(self):
        return b'+OK', [f'{i + 1} u{i + 1}'.encode() for i in range(len(FakePOP3.mails))], 0

    def retr(self, n):
        return b'+OK', FakePOP3.mails[n - 1].split(b'\n'), 0

    def stat(self):
        return len(FakePOP3.mails), 0

    def quit(self):
        pass


@pytest.fixture
def pop3(monkeypatch):
    FakePOP3.mails = [raw_mail('first', 'hello'), raw_mail('second', '本文です', ('見積.pdf', b'%PDF-1.4 x'), '<p>本文</p>'),
                      raw_mail('third', 'big', ('big.pdf', b'0' * 2048))]
    FakePOP3.logins = []
    monkeypatch.setattr('poplib.POP3_SSL', FakePOP3)
    return FakePOP3


def app(secret='s3cret', pw='pw'):
    cfg = make_config(pop3=Server('pop.test', 995, 'ssl', 'info@example.com', pw), internal_secret=secret)
    return create_app(cfg).test_client()


def test_secret_required(pop3):
    c = app()
    assert c.post('/internal/pop3/edu', json={}).status_code == 403
    assert c.post('/internal/pop3/edu', json={}, headers={'X-Internal-Secret': 'nope'}).status_code == 403
    assert app(secret='').post('/internal/pop3/edu', json={}, headers={'X-Internal-Secret': ''}).status_code == 403


def test_new_messages_only_newest_first(pop3):
    res = app().post('/internal/pop3/edu', json={'known': ['u1'], 'max_attachment_mb': 0.001},
                     headers={'X-Internal-Secret': 's3cret'})
    assert res.status_code == 200
    d = res.json
    assert (d['account'], d['total'], d['new']) == ('info@example.com', 3, 2)
    third, second = d['result']
    assert [third['uidl'], second['uidl']] == ['u3', 'u2']
    assert second['subject'] == 'second' and '本文です' in second['text'] and '<p>本文</p>' in second['html']
    (att,) = second['attachments']
    assert (att['filename'], att['content_type']) == ('見積.pdf', 'application/pdf')
    assert base64.b64decode(att['data']) == b'%PDF-1.4 x'
    # larger than max_attachment: listed without its contents
    assert third['attachments'][0]['data'] is None and third['attachments'][0]['size'] == 2048


def test_limit_and_errors(pop3):
    c = app()
    h = {'X-Internal-Secret': 's3cret'}
    assert len(c.post('/internal/pop3/edu', json={'limit': 1}, headers=h).json['result']) == 1
    assert c.post('/internal/pop3/edu', json={'known': ['u1', 'u2', 'u3']}, headers=h).json['result'] == []
    assert app(pw='wrong').post('/internal/pop3/edu', json={}, headers=h).status_code == 502
