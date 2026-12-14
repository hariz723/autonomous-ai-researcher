"""Unit tests for Argon2id password hashing, JWT tokens, and SQLAlchemy metadata."""

import time
import uuid

import jwt
import pytest

from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.models import Base


def test_argon2_password_hashing_and_verification() -> None:
    hashed = hash_password("CorrectHorseBatteryStaple!99")
    assert hashed.startswith("$argon2")
    assert verify_password("CorrectHorseBatteryStaple!99", hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_refresh_token_hash_is_deterministic_sha256() -> None:
    digest1 = hash_refresh_token("sample-refresh-token")
    digest2 = hash_refresh_token("sample-refresh-token")
    assert len(digest1) == 64
    assert digest1 == digest2


def test_jwt_create_and_decode_roundtrip(test_settings: Settings) -> None:
    user_id = uuid.uuid4()
    token, expires_in = create_access_token(
        user_id=user_id,
        role="reviewer",
        settings=test_settings,
    )
    assert expires_in == test_settings.access_token_expire_minutes * 60
    decoded = decode_access_token(token, test_settings)
    assert decoded.sub == user_id
    assert decoded.role == "reviewer"
    assert decoded.token_type == "access"


def test_jwt_rejects_expired_tampered_or_wrong_type(test_settings: Settings) -> None:
    user_id = uuid.uuid4()
    token, _ = create_access_token(user_id=user_id, role="researcher", settings=test_settings)
    tampered = token[:-4] + "xxxx"
    with pytest.raises(UnauthorizedError):
        decode_access_token(tampered, test_settings)

    expired_payload = {
        "sub": str(user_id),
        "role": "researcher",
        "jti": "expired-jti",
        "iat": int(time.time()) - 120,
        "exp": int(time.time()) - 60,
        "token_type": "access",
    }
    expired_token = jwt.encode(
        expired_payload,
        test_settings.jwt_secret_key.get_secret_value(),
        algorithm=test_settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(expired_token, test_settings)

    wrong_type_payload = {
        "sub": str(user_id),
        "role": "researcher",
        "jti": "refresh-jti",
        "iat": int(time.time()),
        "exp": int(time.time()) + 300,
        "token_type": "refresh",
    }
    wrong_type_token = jwt.encode(
        wrong_type_payload,
        test_settings.jwt_secret_key.get_secret_value(),
        algorithm=test_settings.jwt_algorithm,
    )
    with pytest.raises(UnauthorizedError):
        decode_access_token(wrong_type_token, test_settings)


def test_sqlalchemy_metadata_registers_all_tables() -> None:
    expected_tables = {
        "users",
        "refresh_tokens",
        "workspaces",
        "workspace_members",
        "documents",
        "request_documents",
        "research_requests",
        "research_sessions",
        "flow_checkpoints",
        "agent_executions",
        "task_executions",
        "run_events",
        "evaluation_results",
        "research_reports",
        "approval_history",
        "source_citations",
        "knowledge_entries",
    }
    assert expected_tables.issubset(set(Base.metadata.tables.keys()))
