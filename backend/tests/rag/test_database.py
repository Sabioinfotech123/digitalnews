"""Unit tests for RAG database connection manager."""

from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from app.core.rag_database import RAGDatabaseManager


@pytest.fixture
def mock_db_manager():
    """Create an isolated RAGDatabaseManager instance."""
    with patch("app.core.rag_database.get_settings") as mock_settings:
        mock_settings.return_value.rag_db_host = "127.0.0.1"
        mock_settings.return_value.rag_db_port = 55433
        mock_settings.return_value.rag_db_name = "company_rag"
        mock_settings.return_value.rag_db_user = "rag_developer_readonly"
        mock_settings.return_value.rag_db_password = "test_secret_password"
        mock_settings.return_value.rag_db_schema = "rag"
        mock_settings.return_value.rag_db_sslmode = "prefer"
        mock_settings.return_value.rag_db_connect_timeout = 5
        mgr = RAGDatabaseManager()
        yield mgr


def test_build_connection_kwargs(mock_db_manager):
    """Verify that connection kwargs are built correctly and include search_path."""
    kwargs = mock_db_manager._build_connection_kwargs()

    assert kwargs["host"] == "127.0.0.1"
    assert kwargs["port"] == 55433
    assert kwargs["dbname"] == "company_rag"
    assert kwargs["user"] == "rag_developer_readonly"
    assert kwargs["password"] == "test_secret_password"
    assert kwargs["options"] == "-c search_path=rag,public"
    assert kwargs["connect_timeout"] == 5


def test_get_connection_enforces_read_only(mock_db_manager):
    """Verify that every borrowed connection explicitly enforces read-only transactions."""
    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_pool.closed = False
    mock_pool.getconn.return_value = mock_conn
    mock_db_manager._pool = mock_pool

    with mock_db_manager.get_connection() as conn:
        assert conn is mock_conn
        mock_conn.set_session.assert_called_once_with(readonly=True, autocommit=True)

    mock_pool.putconn.assert_called_once_with(mock_conn)


def test_pool_initialization_masks_password_on_error():
    """Verify that database pool failure does not expose passwords in error logs/messages."""
    with patch("app.core.rag_database.get_settings") as mock_settings:
        mock_settings.return_value.rag_db_host = "invalid.host.domain"
        mock_settings.return_value.rag_db_port = 55433
        mock_settings.return_value.rag_db_name = "company_rag"
        mock_settings.return_value.rag_db_user = "rag_developer_readonly"
        mock_settings.return_value.rag_db_password = "SuperSecretPassword123"
        mock_settings.return_value.rag_db_schema = "rag"
        mock_settings.return_value.rag_db_sslmode = "prefer"
        mock_settings.return_value.rag_db_connect_timeout = 1

        mgr = RAGDatabaseManager()

        with patch("psycopg2.pool.ThreadedConnectionPool", side_effect=Exception("could not connect: SuperSecretPassword123")):
            with pytest.raises(RuntimeError) as exc_info:
                mgr.initialize_pool()

            assert "SuperSecretPassword123" not in str(exc_info.value)
            assert "******" in str(exc_info.value)


def test_check_database_health_unconfigured():
    """Verify health check returns unconfigured status when password is blank."""
    with patch("app.core.rag_database.get_settings") as mock_settings:
        mock_settings.return_value.rag_db_host = "127.0.0.1"
        mock_settings.return_value.rag_db_port = 55433
        mock_settings.return_value.rag_db_name = "company_rag"
        mock_settings.return_value.rag_db_user = "rag_developer_readonly"
        mock_settings.return_value.rag_db_password = ""
        mock_settings.return_value.rag_db_schema = "rag"

        mgr = RAGDatabaseManager()
        health = mgr.check_database_health()

        assert health["status"] == "unconfigured"
        assert health["pgvector_installed"] is False
        assert "blank" in health["message"]


def test_check_database_health_connected():
    """Verify health check returns connected status with pgvector version."""
    mgr = RAGDatabaseManager()
    mock_cursor = MagicMock()
    mock_cursor.__enter__.return_value = mock_cursor
    mock_cursor.fetchone.side_effect = [
        {"db": "company_rag", "usr": "rag_developer_readonly", "ver": "PostgreSQL 16.15"},
        {"extname": "vector", "extversion": "0.8.7"},
    ]

    with patch.object(mgr, "get_cursor", return_value=mock_cursor):
        mgr.settings.rag_db_password = "set"
        health = mgr.check_database_health()

        assert health["status"] == "connected"
        assert health["database"] == "company_rag"
        assert health["pgvector_installed"] is True
        assert health["pgvector_version"] == "0.8.7"
