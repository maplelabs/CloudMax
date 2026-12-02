"""
Unit tests for src.server.utilities.auth_utils.

These tests exercise password hashing/verification and JWT access/refresh
token creation and decoding in isolation. No database, network, or other
external services are required.
"""

import time

import jwt
import pytest

from src.server.utilities import auth_utils


class TestPasswordHashing:
    def test_hash_password_returns_different_value_than_plain(self):
        hashed = auth_utils.hash_password("Sup3rSecret!")
        assert hashed != "Sup3rSecret!"
        assert isinstance(hashed, str)

    def test_hash_password_is_salted_and_non_deterministic(self):
        hash_one = auth_utils.hash_password("same-password")
        hash_two = auth_utils.hash_password("same-password")
        assert hash_one != hash_two

    def test_verify_password_succeeds_for_correct_password(self):
        hashed = auth_utils.hash_password("correct-horse")
        assert auth_utils.verify_password("correct-horse", hashed) is True

    def test_verify_password_fails_for_incorrect_password(self):
        hashed = auth_utils.hash_password("correct-horse")
        assert auth_utils.verify_password("wrong-password", hashed) is False

    def test_verify_password_raises_for_unrecognized_hash_format(self):
        # passlib cannot identify a hash that isn't in a known scheme format
        # (e.g. not bcrypt) and raises instead of silently returning False.
        from passlib.exc import UnknownHashError

        with pytest.raises(UnknownHashError):
            auth_utils.verify_password("anything", "not-a-real-hash")


class TestTokenHashing:
    def test_hash_token_returns_different_value_than_plain(self):
        hashed = auth_utils.hash_token("refresh-token-value")
        assert hashed != "refresh-token-value"

    def test_verify_token_succeeds_for_correct_token(self):
        hashed = auth_utils.hash_token("refresh-token-value")
        assert auth_utils.verify_token("refresh-token-value", hashed) is True

    def test_verify_token_fails_for_incorrect_token(self):
        hashed = auth_utils.hash_token("refresh-token-value")
        assert auth_utils.verify_token("other-token-value", hashed) is False


class TestAccessToken:
    def test_create_access_token_contains_expected_claims(self):
        token = auth_utils.create_access_token({"sub": "1", "email": "a@b.com", "admin": False})
        payload = jwt.decode(token, auth_utils.JWT_SECRET_KEY, algorithms=[auth_utils.JWT_ALGORITHM])

        assert payload["sub"] == "1"
        assert payload["email"] == "a@b.com"
        assert payload["admin"] is False
        assert payload["type"] == "access"
        assert "exp" in payload
        assert "iat" in payload

    def test_decode_token_round_trips_access_token(self):
        token = auth_utils.create_access_token({"sub": "42"})
        decoded = auth_utils.decode_token(token)

        assert decoded is not None
        assert decoded["sub"] == "42"
        assert decoded["type"] == "access"

    def test_decode_token_returns_none_for_invalid_token(self):
        assert auth_utils.decode_token("not-a-valid-jwt") is None

    def test_decode_token_returns_none_for_tampered_signature(self):
        token = auth_utils.create_access_token({"sub": "1"})
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")

        assert auth_utils.decode_token(tampered) is None

    def test_decode_token_returns_none_for_expired_token(self):
        # Build an already-expired token directly, bypassing create_access_token's
        # fixed future expiry, to deterministically exercise the expiry branch.
        import datetime as dt

        expired_payload = {
            "sub": "1",
            "exp": dt.datetime.utcnow() - dt.timedelta(minutes=1),
            "iat": dt.datetime.utcnow() - dt.timedelta(minutes=2),
            "type": "access",
        }
        expired_token = jwt.encode(
            expired_payload, auth_utils.JWT_SECRET_KEY, algorithm=auth_utils.JWT_ALGORITHM
        )

        assert auth_utils.decode_token(expired_token) is None


class TestRefreshToken:
    def test_create_refresh_token_returns_token_and_future_expiry(self):
        token, expires_at = auth_utils.create_refresh_token({"sub": "1"})

        assert isinstance(token, str)
        decoded = auth_utils.decode_token(token)
        assert decoded["type"] == "refresh"
        assert "jti" in decoded
        assert expires_at.timestamp() > time.time()

    def test_create_refresh_token_generates_unique_jti_per_call(self):
        _, _ = auth_utils.create_refresh_token({"sub": "1"})
        token_one, _ = auth_utils.create_refresh_token({"sub": "1"})
        token_two, _ = auth_utils.create_refresh_token({"sub": "1"})

        jti_one = auth_utils.decode_token(token_one)["jti"]
        jti_two = auth_utils.decode_token(token_two)["jti"]
        assert jti_one != jti_two
