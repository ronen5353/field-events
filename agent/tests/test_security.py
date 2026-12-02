import pytest

from agent.security import SignatureError, sign, verify

BODY = b'{"title":"x"}'
NOW = 1_800_000_000


def test_valid_signature_passes():
    verify("s3cret", str(NOW), sign("s3cret", NOW, BODY), BODY, max_skew_seconds=300, now=NOW)


@pytest.mark.parametrize(("secret", "ts", "body", "why"), [
    ("other", NOW, BODY, "wrong secret"),
    ("s3cret", NOW, b'{"title":"y"}', "tampered body"),
    ("s3cret", NOW - 301, BODY, "too old (replay)"),
    ("s3cret", NOW + 301, BODY, "from the future"),
])
def test_invalid_signature_rejected(secret, ts, body, why):
    with pytest.raises(SignatureError):
        # the "source" signs BODY; verification happens on `body` (differs only in the tampered case)
        verify("s3cret", str(ts), sign(secret, ts, BODY), body, max_skew_seconds=300, now=NOW)


def test_timestamp_is_part_of_the_signature():
    sig = sign("s3cret", NOW, BODY)
    with pytest.raises(SignatureError):  # attacker re-stamps an old captured request
        verify("s3cret", str(NOW + 10), sig, BODY, max_skew_seconds=300, now=NOW)


@pytest.mark.parametrize(("ts", "sig"), [(None, "sha256=ab"), (str(NOW), None), ("abc", "sha256=ab")])
def test_missing_or_malformed_headers_rejected(ts, sig):
    with pytest.raises(SignatureError):
        verify("s3cret", ts, sig, BODY, max_skew_seconds=300, now=NOW)
