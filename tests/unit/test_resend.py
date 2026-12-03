import httpx
import pytest

from app.integrations.resend import Resend, SendResult


@pytest.mark.parametrize("status,body,result", [
    (200, {"id": "receipt"}, SendResult("accepted", "receipt")),
    (200, {}, SendResult("ambiguous")),
    (503, {}, SendResult("ambiguous")),
    (429, {"name": "rate_limit_exceeded"}, SendResult("retry", retry_after=120)),
    (429, {"name": "monthly_quota_exceeded"}, SendResult("failed")),
    (409, {"name": "invalid_idempotent_request"}, SendResult("uncertain")),
    (409, {"name": "concurrent_idempotent_requests"}, SendResult("ambiguous")),
    (403, {}, SendResult("failed")),
])
def test_resend_response(status, body, result):
    def handle(request):
        assert request.headers["Idempotency-Key"] == "job"
        assert request.headers["Authorization"] == "Bearer test"
        assert request.content == b'{"text":"test"}'
        return httpx.Response(status, json=body, headers={"Retry-After": "120"})
    assert Resend("test", httpx.MockTransport(handle)).send("job", '{"text":"test"}') == result


def test_timeout_is_uncertain():
    def timeout(request):
        raise httpx.ReadTimeout("lost response", request=request)
    assert Resend("test", httpx.MockTransport(timeout)).send("job", "{}") == SendResult("ambiguous")
