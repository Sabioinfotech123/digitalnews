"""Dedicated connection manager for Company RAG PostgreSQL database.

Provides thread-safe connection pooling, read-only session enforcement,
safe parameterized queries, and sanitized database health checks.
Completely separate from AK News SQLAlchemy SessionLocal.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Dict, Generator, List, Optional, Tuple

import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor

from app.core.config import get_settings

logger = logging.getLogger("aknews.rag_database")


class RAGDatabaseManager:
    """Thread-safe connection pool manager for Company RAG pgvector database."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._pool: Optional[pool.ThreadedConnectionPool] = None
        self._min_conn: int = 1
        self._max_conn: int = 10

    def _build_connection_kwargs(self) -> Dict[str, Any]:
        """Build connection kwargs from settings with credentials protected."""
        return {
            "host": self.settings.rag_db_host,
            "port": self.settings.rag_db_port,
            "dbname": self.settings.rag_db_name,
            "user": self.settings.rag_db_user,
            "password": self.settings.rag_db_password or "",
            "sslmode": self.settings.rag_db_sslmode,
            "connect_timeout": self.settings.rag_db_connect_timeout,
            "application_name": "aknews_rag_retrieval",
            "options": f"-c search_path={self.settings.rag_db_schema},public",
        }

    def initialize_pool(self, min_conn: int = 1, max_conn: int = 10) -> None:
        """Initialize the connection pool if not already initialized."""
        if self._pool is not None and not self._pool.closed:
            return

        self._min_conn = min_conn
        self._max_conn = max_conn
        kwargs = self._build_connection_kwargs()

        logger.info(
            "Initializing RAG database pool: host=%s, port=%s, db=%s, user=%s, timeout=%ss",
            kwargs["host"],
            kwargs["port"],
            kwargs["dbname"],
            kwargs["user"],
            kwargs["connect_timeout"],
        )

        try:
            self._pool = pool.ThreadedConnectionPool(
                minconn=self._min_conn,
                maxconn=self._max_conn,
                **kwargs,
            )
            logger.info("RAG database pool initialized successfully.")
        except Exception as exc:
            sanitized = str(exc)
            if kwargs.get("password"):
                sanitized = sanitized.replace(kwargs["password"], "******")
            logger.error("RAG database pool initialization failed: %s", sanitized)
            raise RuntimeError(f"RAG database pool initialization error: {sanitized}") from None

    @contextmanager
    def get_connection(self) -> Generator[psycopg2.extensions.connection, None, None]:
        """Borrow a connection from the pool, enforce read-only, and ensure release."""
        if self._pool is None or self._pool.closed:
            self.initialize_pool(self._min_conn, self._max_conn)

        conn = None
        try:
            conn = self._pool.getconn()
            # Enforce read-only transaction for safety
            conn.set_session(readonly=True, autocommit=True)
            yield conn
        finally:
            if conn is not None and self._pool is not None and not self._pool.closed:
                try:
                    self._pool.putconn(conn)
                except Exception as release_exc:
                    logger.warning("Error returning RAG connection to pool: %s", release_exc)

    @contextmanager
    def get_cursor(self, dict_cursor: bool = True) -> Generator[psycopg2.extensions.cursor, None, None]:
        """Borrow a connection and provide a cursor."""
        factory = RealDictCursor if dict_cursor else None
        with self.get_connection() as conn:
            with conn.cursor(cursor_factory=factory) as cur:
                yield cur

    def execute_query(
        self,
        query: str,
        params: Optional[Tuple[Any, ...] | Dict[str, Any]] = None,
        dict_cursor: bool = True,
    ) -> List[Dict[str, Any]]:
        """Execute a safe, parameterized read-only query and return all matching rows."""
        with self.get_cursor(dict_cursor=dict_cursor) as cur:
            cur.execute(query, params or ())
            rows = cur.fetchall()
            return [dict(r) for r in rows] if dict_cursor else rows

    def execute_query_one(
        self,
        query: str,
        params: Optional[Tuple[Any, ...] | Dict[str, Any]] = None,
        dict_cursor: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """Execute a safe, parameterized read-only query and return a single row."""
        with self.get_cursor(dict_cursor=dict_cursor) as cur:
            cur.execute(query, params or ())
            row = cur.fetchone()
            if row is None:
                return None
            return dict(row) if dict_cursor else row

    def check_database_health(self) -> Dict[str, Any]:
        """Perform a sanitized database health check without exposing credentials."""
        base_info = {
            "database": self.settings.rag_db_name,
            "user": self.settings.rag_db_user,
            "schema_name": self.settings.rag_db_schema,
            "host": self.settings.rag_db_host,
            "port": self.settings.rag_db_port,
            "version": None,
            "pgvector_installed": False,
            "pgvector_version": None,
        }

        if not self.settings.rag_db_password or not self.settings.rag_db_password.strip():
            return {
                **base_info,
                "status": "unconfigured",
                "message": "RAG database password not set in .env (RAG_DB_PASSWORD is blank).",
            }

        try:
            with self.get_cursor() as cur:
                cur.execute("SELECT current_database() AS db, current_user AS usr, version() AS ver;")
                ident = cur.fetchone()

                cur.execute("SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';")
                vec_ext = cur.fetchone()

                return {
                    "status": "connected",
                    "database": ident["db"],
                    "user": ident["usr"],
                    "version": ident["ver"],
                    "schema_name": self.settings.rag_db_schema,
                    "host": self.settings.rag_db_host,
                    "port": self.settings.rag_db_port,
                    "pgvector_installed": bool(vec_ext),
                    "pgvector_version": vec_ext["extversion"] if vec_ext else None,
                    "message": "Successfully connected to Company RAG database with pgvector.",
                }
        except Exception as exc:
            sanitized = str(exc)
            if self.settings.rag_db_password:
                sanitized = sanitized.replace(self.settings.rag_db_password, "******")
            logger.warning("RAG database health check failed: %s", sanitized)
            return {
                **base_info,
                "status": "unavailable",
                "message": sanitized,
            }

    def close(self) -> None:
        """Close all connections in the pool."""
        if self._pool is not None and not self._pool.closed:
            self._pool.closeall()
            logger.info("RAG database pool closed.")


# Singleton instance for AK News backend
rag_db_manager = RAGDatabaseManager()
