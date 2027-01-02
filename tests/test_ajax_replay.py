"""Synthetic responses only."""
from unittest.mock import Mock

import httpx
import pytest

from fastpospal.raw import PospalApiError, PospalClient, PospalOutcomeUnknown


@pytest.fixture
def client(monkeypatch):
    with PospalClient("", "", session_file=None) as api:
        api.store_host = "https://example.invalid"
        monkeypatch.setattr(api, "ensure_login", Mock())
        monkeypatch.setattr(api, "login", Mock())
        api._client.close()
        api._client = httpx.Client(transport=httpx.MockTransport(lambda r: api.reply(r)),
                                   follow_redirects=True)
        yield api


@pytest.mark.parametrize("method", ["ajax", "ajax_form"])
@pytest.mark.parametrize("response", [
    httpx.Response(200, text="<html>/Account/Signin</html>"),
    httpx.Response(200, text="private-marker"),
    httpx.Response(307, headers={"Location": "/again"}),
    httpx.Response(503, json={"successed": False}),
    httpx.ReadTimeout("private-marker"),
])
def test_unknown_outcome_never_replayed(client, method, response):
    client.reply = Mock(side_effect=[response, httpx.Response(200, json={})])
    with pytest.raises(PospalOutcomeUnknown) as error:
        getattr(client, method)("/example/change", [("x", "1")] if method == "ajax_form" else {"x": "1"})
    assert isinstance(error.value, PospalApiError)
    assert "private-marker" not in str(error.value)
    client.reply.assert_called_once()
    client.login.assert_not_called()


def test_known_query_can_reauthenticate_once(client):
    login = httpx.Response(200, text="<html>website.account.login.js</html>")
    client.reply = Mock(side_effect=[login, login])
    with pytest.raises(PospalOutcomeUnknown):
        client.ajax("/Product/FindProduct")
    assert client.reply.call_count == 2
    client.login.assert_called_once_with(force=True)


def test_business_error_is_returned_unchanged(client):
    client.reply = Mock(return_value=httpx.Response(200, json={"successed": False}))
    assert client.ajax("/example/change") == {"successed": False}
    client.reply.assert_called_once()
