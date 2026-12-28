from __future__ import annotations

import unittest

import _temp
from app.db.users import get_user_by_id
from app.schemas.auth import (
    ChangePasswordRequest,
    SetupRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from app.schemas.watchlist import WatchlistSaveRequest
from app.services.auth import AuthService, LoginThrottle, hash_token, verify_password
from app.services.errors import (
    AuthenticationError,
    NotFoundError,
    ServiceError,
    TooManyAttemptsError,
)
from app.services.users import AccountService, UserAdminService
from app.services.watchlists import WatchlistService


class IsolatedAuthTestCase(_temp.IsolatedDataTestCase):
    temp_name = "auth"

    def setUp(self) -> None:
        super().setUp()
        self.auth = AuthService()
        self.users = UserAdminService()
        self.account = AccountService()

    def _setup_admin(self, password: str = "password-sicura") -> str:
        admin = self.auth.setup_initial_admin(
            SetupRequest(username="utente", password=password)
        )
        return admin.id


class SetupTests(IsolatedAuthTestCase):
    def test_setup_creates_admin_once(self) -> None:
        self.assertTrue(self.auth.needs_setup())
        admin = self.auth.setup_initial_admin(
            SetupRequest(username="utente", password="password-sicura")
        )
        self.assertEqual(admin.role, "admin")
        self.assertTrue(admin.can_delete)
        self.assertFalse(self.auth.needs_setup())

        with self.assertRaises(ServiceError):
            self.auth.setup_initial_admin(
                SetupRequest(username="altro", password="password-sicura")
            )

    def test_password_is_stored_hashed(self) -> None:
        admin_id = self._setup_admin()
        user = get_user_by_id(admin_id)
        assert user is not None
        self.assertNotIn("password-sicura", str(user["password_hash"]))
        self.assertTrue(verify_password("password-sicura", str(user["password_hash"])))


class LoginTests(IsolatedAuthTestCase):
    def test_login_and_authenticate(self) -> None:
        self._setup_admin()
        user, token = self.auth.login("utente", "password-sicura")
        self.assertEqual(user.username, "utente")

        resolved = self.auth.resolve_session(token).user
        self.assertEqual(resolved.id, user.id)

    def test_login_is_case_insensitive_on_username(self) -> None:
        self._setup_admin()
        user, _ = self.auth.login("UTENTE", "password-sicura")
        self.assertEqual(user.username, "utente")

    def test_wrong_password_rejected(self) -> None:
        self._setup_admin()
        with self.assertRaises(AuthenticationError):
            self.auth.login("utente", "sbagliata-123")

    def test_unknown_user_rejected(self) -> None:
        self._setup_admin()
        with self.assertRaises(AuthenticationError):
            self.auth.login("ignoto", "password-sicura")

    def test_invalid_token_rejected(self) -> None:
        self._setup_admin()
        for bad_token in (None, "", "token-falso"):
            with self.assertRaises(AuthenticationError):
                self.auth.resolve_session(bad_token)

    def test_logout_invalidates_session(self) -> None:
        self._setup_admin()
        _, token = self.auth.login("utente", "password-sicura")
        self.auth.logout(token)
        with self.assertRaises(AuthenticationError):
            self.auth.resolve_session(token)

    def test_throttle_blocks_after_repeated_failures(self) -> None:
        self._setup_admin()
        for _ in range(5):
            with self.assertRaises(AuthenticationError):
                self.auth.login("utente", "sbagliata-123")
        with self.assertRaises(TooManyAttemptsError):
            self.auth.login("utente", "password-sicura")


class LoginThrottleMemoryTests(unittest.TestCase):
    """La memoria del throttle deve restare vincolata anche sotto abuso."""

    def test_check_does_not_track_unknown_usernames(self) -> None:
        throttle = LoginThrottle()
        for index in range(10_000):
            throttle.check(f"utente-inventato-{index}")
        self.assertEqual(len(throttle._failures), 0)

    def test_failures_are_capped(self) -> None:
        throttle = LoginThrottle()
        for index in range(LoginThrottle._MAX_TRACKED + 500):
            throttle.record_failure(f"utente-{index}")
        self.assertLessEqual(len(throttle._failures), LoginThrottle._MAX_TRACKED)

    def test_expired_entries_are_pruned_on_new_failure(self) -> None:
        throttle = LoginThrottle(window_seconds=0)
        throttle.record_failure("vecchio")
        throttle.record_failure("nuovo")
        self.assertNotIn("vecchio", throttle._failures)

    def test_lockout_still_works_at_cap(self) -> None:
        throttle = LoginThrottle(max_failures=3)
        for _ in range(3):
            throttle.record_failure("bersaglio")
        with self.assertRaises(TooManyAttemptsError):
            throttle.check("bersaglio")


class UserAdminTests(IsolatedAuthTestCase):
    def test_create_member_without_delete_permission(self) -> None:
        self._setup_admin()
        member = self.users.create(
            UserCreateRequest(username="ospite", password="password-ospite")
        )
        self.assertEqual(member.role, "member")
        self.assertFalse(member.can_delete)

        listed = self.users.list()
        self.assertEqual(listed.total, 2)

    def test_duplicate_username_rejected(self) -> None:
        self._setup_admin()
        with self.assertRaises(ServiceError):
            self.users.create(
                UserCreateRequest(username="Utente", password="password-ospite")
            )

    def test_admin_grants_delete_permission(self) -> None:
        self._setup_admin()
        member = self.users.create(
            UserCreateRequest(username="ospite", password="password-ospite")
        )
        updated = self.users.update(member.id, UserUpdateRequest(can_delete=True))
        self.assertTrue(updated.can_delete)

    def test_admin_cannot_be_limited_or_deleted(self) -> None:
        admin_id = self._setup_admin()
        with self.assertRaises(ServiceError):
            self.users.update(admin_id, UserUpdateRequest(is_active=False))
        with self.assertRaises(ServiceError):
            self.users.update(admin_id, UserUpdateRequest(can_delete=False))
        with self.assertRaises(ServiceError):
            self.users.delete(admin_id)

    def test_deactivation_kills_active_sessions(self) -> None:
        self._setup_admin()
        member = self.users.create(
            UserCreateRequest(username="ospite", password="password-ospite")
        )
        _, token = self.auth.login("ospite", "password-ospite")
        self.auth.resolve_session(token)

        self.users.update(member.id, UserUpdateRequest(is_active=False))
        with self.assertRaises(AuthenticationError):
            self.auth.resolve_session(token)
        with self.assertRaises(AuthenticationError):
            self.auth.login("ospite", "password-ospite")

    def test_delete_member(self) -> None:
        self._setup_admin()
        member = self.users.create(
            UserCreateRequest(username="ospite", password="password-ospite")
        )
        self.users.delete(member.id)
        with self.assertRaises(NotFoundError):
            self.users.update(member.id, UserUpdateRequest(can_delete=True))


class AccountTests(IsolatedAuthTestCase):
    def test_change_password_requires_current(self) -> None:
        admin_id = self._setup_admin()
        with self.assertRaises(AuthenticationError):
            self.account.change_password(
                admin_id,
                ChangePasswordRequest(
                    current_password="sbagliata-123",
                    new_password="nuova-password",
                ),
                current_token_hash=None,
            )

    def test_change_password_keeps_current_session(self) -> None:
        admin_id = self._setup_admin()
        _, token_current = self.auth.login("utente", "password-sicura")
        _, token_other = self.auth.login("utente", "password-sicura")

        self.account.change_password(
            admin_id,
            ChangePasswordRequest(
                current_password="password-sicura",
                new_password="nuova-password",
            ),
            current_token_hash=hash_token(token_current),
        )

        self.auth.resolve_session(token_current)
        with self.assertRaises(AuthenticationError):
            self.auth.resolve_session(token_other)
        self.auth.login("utente", "nuova-password")


class PerUserDataIsolationTests(IsolatedAuthTestCase):
    def test_watchlists_are_per_user(self) -> None:
        admin_id = self._setup_admin()
        member = self.users.create(
            UserCreateRequest(username="ospite", password="password-ospite")
        )
        watchlists = WatchlistService()

        watchlists.save(admin_id, WatchlistSaveRequest(name="Mia", payload={"a": 1}))
        self.assertEqual(watchlists.list(admin_id).total, 1)
        self.assertEqual(watchlists.list(member.id).total, 0)

        saved = watchlists.list(admin_id).results[0]
        with self.assertRaises(NotFoundError):
            watchlists.delete(member.id, saved.id)
