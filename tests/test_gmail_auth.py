from types import SimpleNamespace as NS
import sys
import pytest
from agents import core, discover


def test_daily_gmail_does_not_open_browser_when_auth_is_missing(env):
    (core.DATA / 'credentials.json').write_text('{}')
    with pytest.raises(core.JobbotError, match='gmail-auth'):
        discover.gmail_alert_urls()
    assert not (core.DATA / 'token.json').exists()


def test_explicit_gmail_auth_is_bounded_and_saves_private_token(env, monkeypatch):
    (core.DATA / 'credentials.json').write_text('{}')
    options = []
    def local_server(**kwargs):
        options.append(kwargs)
        return NS(to_json=lambda: '{"token": "example"}')
    factory = NS(from_client_secrets_file=lambda *a: NS(run_local_server=local_server))
    monkeypatch.setitem(sys.modules, 'google_auth_oauthlib.flow', NS(InstalledAppFlow=factory))
    discover.gmail_credentials(interactive=True)
    assert options == [{'port': 0, 'timeout_seconds': 120}]
    assert (core.DATA / 'token.json').stat().st_mode & 0o777 == 0o600


def test_gmail_alerts_follow_all_pages_and_the_supplied_cursor(env, monkeypatch):
    import base64
    calls = []
    def listing(**kwargs):
        calls.append(kwargs)
        if 'pageToken' not in kwargs:
            return NS(execute=lambda: {'messages': [{'id': '1'}], 'nextPageToken': 'next'})
        return NS(execute=lambda: {'messages': [{'id': '2'}]})
    def message(**kwargs):
        url = f"https://boards.greenhouse.io/acme/jobs/{kwargs['id']}"
        body = base64.urlsafe_b64encode(url.encode()).decode()
        return NS(execute=lambda: {'payload': {'mimeType': 'text/plain', 'body': {'data': body}}})
    service = NS(users=lambda: NS(messages=lambda: NS(list=listing, get=message)))
    monkeypatch.setattr(discover, 'gmail_credentials', lambda: object())
    monkeypatch.setattr('googleapiclient.discovery.build', lambda *args, **kwargs: service)
    assert discover.gmail_alert_urls(after=123) == [f'https://boards.greenhouse.io/acme/jobs/{i}' for i in (1, 2)]
    assert all(call['q'].endswith('after:123') for call in calls)
    assert calls[1]['pageToken'] == 'next'
