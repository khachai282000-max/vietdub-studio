from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from .storage import BASE_DIR

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "vietdub.db"

SESSION_COOKIE_NAME = "vietdub_session"
SESSION_TTL_DAYS = 7
PBKDF2_ITERS = 200_000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), PBKDF2_ITERS)
    return f"pbkdf2_sha256${PBKDF2_ITERS}${salt}${dk.hex()}"


def _verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iters_s, salt, digest_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            int(iters_s),
        )
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalize_username(username: str) -> str:
    u = (username or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,32}", u):
        raise ValueError("Tên đăng nhập phải dài 3–32 ký tự, chỉ gồm chữ thường, số, '.', '_' hoặc '-'.")
    return u


def init_auth_db() -> dict[str, Any]:
    """
    Initializes SQLite tables and ensures at least one Admin account exists.
    Returns bootstrap info (including whether the default admin password is still in use).
    """
    conn = _connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                status TEXT NOT NULL DEFAULT 'active',
                max_projects INTEGER NOT NULL DEFAULT 30,
                created_at TEXT NOT NULL,
                last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )

        # Ensure default admin account exists
        admin_user = (os.getenv("ADMIN_USERNAME") or "admin").strip().lower()
        admin_pass = (os.getenv("ADMIN_PASSWORD") or "admin123").strip()
        row = conn.execute("SELECT id, username, password_hash FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO users (username, display_name, password_hash, role, status, max_projects, created_at)
                VALUES (?, ?, ?, 'admin', 'active', 0, ?)
                """,
                (admin_user, "Quản trị viên", _hash_password(admin_pass), _now_iso()),
            )
            conn.commit()
            row = conn.execute("SELECT id, username, password_hash FROM users WHERE role = 'admin' LIMIT 1").fetchone()

        # Purge expired sessions on boot
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_now_iso(),))
        conn.commit()

        return {
            "admin_id": int(row["id"]),
            "admin_username": str(row["username"]),
            "using_default_password": _verify_password("admin123", str(row["password_hash"])),
        }
    finally:
        conn.close()


def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "username": str(row["username"]),
        "display_name": str(row["display_name"]),
        "role": str(row["role"]),
        "status": str(row["status"]),
        "max_projects": int(row["max_projects"]),
        "created_at": str(row["created_at"]),
        "last_login_at": row["last_login_at"],
    }


def authenticate_user(username: str, password: str) -> tuple[dict[str, Any], str]:
    """
    Verifies credentials, ensures account is active, creates a signed random session token.
    Returns (user_dict, raw_session_token).
    """
    u = (username or "").strip().lower()
    if not u or not password:
        raise ValueError("Vui lòng nhập đầy đủ tên đăng nhập và mật khẩu.")

    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (u,)).fetchone()
        if not row or not _verify_password(password, str(row["password_hash"])):
            raise ValueError("Sai tên đăng nhập hoặc mật khẩu.")

        status = str(row["status"])
        if status == "pending":
            raise PermissionError("Tài khoản của bạn đang chờ Admin phê duyệt. Vui lòng liên hệ quản trị viên.")
        if status == "locked":
            raise PermissionError("Tài khoản của bạn đã bị khóa bởi quản trị viên.")

        raw_token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires = now + timedelta(days=SESSION_TTL_DAYS)
        conn.execute(
            "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (_hash_token(raw_token), int(row["id"]), now.isoformat(), expires.isoformat()),
        )
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now.isoformat(), int(row["id"])))
        conn.commit()
        user = _row_to_user(row)
        user["last_login_at"] = now.isoformat()
        user["is_default_admin_password"] = (
            user["role"] == "admin" and _verify_password("admin123", str(row["password_hash"]))
        )
        return user, raw_token
    finally:
        conn.close()


def get_user_by_session_token(raw_token: Optional[str]) -> Optional[dict[str, Any]]:
    if not raw_token:
        return None
    th = _hash_token(raw_token)
    now_iso = _now_iso()
    conn = _connect()
    try:
        row = conn.execute(
            """
            SELECT u.*, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (th,),
        ).fetchone()
        if not row:
            return None
        if str(row["expires_at"]) < now_iso or str(row["status"]) != "active":
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (th,))
            conn.commit()
            return None
        user = _row_to_user(row)
        user["is_default_admin_password"] = (
            user["role"] == "admin" and _verify_password("admin123", str(row["password_hash"]))
        )
        return user
    finally:
        conn.close()


def revoke_session(raw_token: Optional[str]) -> None:
    if not raw_token:
        return
    conn = _connect()
    try:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(raw_token),))
        conn.commit()
    finally:
        conn.close()


def revoke_user_sessions(user_id: int) -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


def create_user(
    username: str,
    password: str,
    display_name: str = "",
    role: str = "user",
    status: str = "active",
    max_projects: int = 30,
) -> dict[str, Any]:
    u = _normalize_username(username)
    if len(password or "") < 6:
        raise ValueError("Mật khẩu phải dài ít nhất 6 ký tự.")
    if role not in ("admin", "user"):
        raise ValueError("Vai trò không hợp lệ.")
    if status not in ("active", "pending", "locked"):
        raise ValueError("Trạng thái tài khoản không hợp lệ.")
    dname = (display_name or "").strip() or u

    conn = _connect()
    try:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (u,)).fetchone()
        if exists:
            raise ValueError(f"Tên đăng nhập '{u}' đã tồn tại.")
        cur = conn.execute(
            """
            INSERT INTO users (username, display_name, password_hash, role, status, max_projects, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (u, dname, _hash_password(password), role, status, max(0, int(max_projects)), _now_iso()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
        return _row_to_user(row)
    finally:
        conn.close()


def list_all_users() -> list[dict[str, Any]]:
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, id ASC"
        ).fetchall()
        return [_row_to_user(r) for r in rows]
    finally:
        conn.close()


def update_user_admin(
    user_id: int,
    actor_user_id: int,
    display_name: Optional[str] = None,
    status: Optional[str] = None,
    role: Optional[str] = None,
    max_projects: Optional[int] = None,
    new_password: Optional[str] = None,
) -> dict[str, Any]:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise ValueError("Không tìm thấy tài khoản.")

        if user_id == actor_user_id:
            if status in ("locked", "pending"):
                raise ValueError("Bạn không thể tự khóa tài khoản Admin đang đăng nhập.")
            if role == "user":
                raise ValueError("Bạn không thể tự hạ quyền Admin của chính mình.")

        updates: list[str] = []
        params: list[Any] = []

        if display_name is not None and display_name.strip():
            updates.append("display_name = ?")
            params.append(display_name.strip()[:64])
        if status is not None:
            if status not in ("active", "pending", "locked"):
                raise ValueError("Trạng thái không hợp lệ.")
            updates.append("status = ?")
            params.append(status)
        if role is not None:
            if role not in ("admin", "user"):
                raise ValueError("Vai trò không hợp lệ.")
            updates.append("role = ?")
            params.append(role)
        if max_projects is not None:
            updates.append("max_projects = ?")
            params.append(max(0, int(max_projects)))
        if new_password is not None and new_password != "":
            if len(new_password) < 6:
                raise ValueError("Mật khẩu mới phải dài ít nhất 6 ký tự.")
            updates.append("password_hash = ?")
            params.append(_hash_password(new_password))

        if updates:
            params.append(user_id)
            conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params)

        # Immediately terminate all sessions if locked or password reset
        if status in ("locked", "pending") or (new_password is not None and new_password != ""):
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

        conn.commit()
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _row_to_user(updated)
    finally:
        conn.close()


def change_own_password(user_id: int, current_password: str, new_password: str) -> None:
    if len(new_password or "") < 6:
        raise ValueError("Mật khẩu mới phải dài ít nhất 6 ký tự.")
    conn = _connect()
    try:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not _verify_password(current_password, str(row["password_hash"])):
            raise ValueError("Mật khẩu hiện tại không đúng.")
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (_hash_password(new_password), user_id))
        conn.commit()
    finally:
        conn.close()


def delete_user_admin(user_id: int, actor_user_id: int) -> bool:
    if user_id == actor_user_id:
        raise ValueError("Không thể tự xóa tài khoản Admin đang đăng nhập.")
    conn = _connect()
    try:
        cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()
