import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from auth import AuthStore, SESSION_LIFETIME


class AuthStoreTests(unittest.TestCase):
    def test_account_throttle_survives_restart_and_covers_login_and_email(self):
        from auth import MAX_LOGIN_FAILURES, LOGIN_FAILURE_WINDOW
        user=self.store.register('limited-user','limited@example.com','strong-pass','strong-pass')
        with patch('auth.time.time',return_value=1000):
            for attempt in range(MAX_LOGIN_FAILURES):
                identifier=user.login if attempt%2 else user.email
                self.assertEqual(self.store.authenticate_with_status(identifier,'wrong-pass')[1],'invalid')
            restarted=AuthStore(self.store.path)
            self.assertEqual(restarted.authenticate_with_status(user.login,'strong-pass')[1],'throttled')
        with patch('auth.time.time',return_value=1001+LOGIN_FAILURE_WINDOW):
            self.assertEqual(restarted.authenticate(user.email,'strong-pass'),user)

    def test_password_change_verifies_old_password_and_revokes_all_sessions(self):
        user=self.store.register('secure-user','secure@example.com','strong-pass','strong-pass')
        token=self.store.create_session(user.id)
        with self.assertRaisesRegex(ValueError,'текущий пароль'):
            self.store.change_password(user.id,'wrong-pass','new-strong-pass','new-strong-pass')
        self.assertIsNotNone(self.store.user_for_session(token))
        self.store.change_password(user.id,'strong-pass','new-strong-pass','new-strong-pass')
        self.assertIsNone(self.store.user_for_session(token))
        self.assertIsNone(self.store.authenticate(user.login,'strong-pass'))
        self.assertEqual(self.store.authenticate(user.login,'new-strong-pass'),user)

    def test_sessions_are_bounded_and_cannot_be_renewed_forever(self):
        from auth import MAX_SESSION_LIFETIME
        user=self.store.register('session-user','session@example.com','strong-pass','strong-pass')
        tokens=[self.store.create_session(user.id) for _ in range(6)]
        self.assertIsNone(self.store.user_for_session(tokens[0]))
        self.assertIsNotNone(self.store.user_for_session(tokens[-1]))
        with self.store._connect() as connection:
            connection.execute('UPDATE sessions SET created_at=?',(int(__import__('time').time())-MAX_SESSION_LIFETIME-1,))
        self.assertIsNone(self.store.user_for_session(tokens[-1],renew=True))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.iterations = patch('auth.PASSWORD_ITERATIONS', 1000)
        self.iterations.start()
        self.addCleanup(self.iterations.stop)
        self.store = AuthStore(self.temp.name + '/users.sqlite3')

    def test_registration_and_login_by_name_or_email(self):
        user = self.store.register('Родитель-1', 'Parent@Example.com', 'strong-pass', 'strong-pass',
                                   telegram_username='@parent_one')
        self.assertEqual(self.store.authenticate('родитель-1', 'strong-pass'), user)
        self.assertEqual(self.store.authenticate('parent@example.COM', 'strong-pass'), user)
        self.assertIsNone(self.store.authenticate('Родитель-1', 'wrong-pass'))
        with sqlite3.connect(self.store.path) as connection:
            row = connection.execute('SELECT password_salt, password_hash FROM users').fetchone()
        self.assertNotEqual(row[0], b'strong-pass')
        self.assertNotEqual(row[1], b'strong-pass')
        self.assertEqual(user.telegram_username, '@parent_one')

    def test_billing_contact_is_required_and_logged_before_checkout(self):
        user = self.store.register('buyer-user', 'buyer@example.com', 'strong-pass', 'strong-pass')
        with self.assertRaisesRegex(ValueError, 'Перед оплатой'):
            self.store.record_checkout_identity(user.id, 'paid')
        updated = self.store.update_billing_contact(user.id, 'buyer_name')
        self.assertEqual(updated.telegram_username, '@buyer_name')
        self.store.record_checkout_identity(user.id, 'paid')
        with sqlite3.connect(self.store.path) as connection:
            events = [row[0] for row in connection.execute(
                "SELECT event FROM account_events WHERE user_id=? ORDER BY id", (user.id,))]
        self.assertEqual(events[-2:], ['billing_contact_updated', 'checkout_identity_verified'])

    def test_registration_validation_and_unique_fields(self):
        cases = [
            ('ab', 'one@example.com', 'strong-pass', 'strong-pass', 'Логин'),
            ('valid-user', 'bad-email', 'strong-pass', 'strong-pass', 'почты'),
            ('valid-user', 'one@example.com', 'short', 'short', '8 символов'),
            ('valid-user', 'one@example.com', 'strong-pass', 'other-pass', 'не совпадают'),
        ]
        for login, email, password, confirmation, message in cases:
            with self.subTest(login=login, email=email), self.assertRaisesRegex(ValueError, message):
                self.store.register(login, email, password, confirmation)
        self.store.register('valid-user', 'one@example.com', 'strong-pass', 'strong-pass')
        with self.assertRaisesRegex(ValueError, 'логин уже занят'):
            self.store.register('VALID-USER', 'two@example.com', 'strong-pass', 'strong-pass')
        with self.assertRaisesRegex(ValueError, 'почтой уже существует'):
            self.store.register('other-user', 'ONE@example.com', 'strong-pass', 'strong-pass')

    def test_old_device_registration_does_not_block_new_users(self):
        from hashlib import sha256
        device='persistent-browser-device-token-12345'
        user=self.store.register('device-user','device@example.com','strong-pass','strong-pass')
        with self.store._connect() as db:
            db.execute('INSERT INTO device_registrations VALUES (?,?,0)',
                       (sha256(device.encode()).digest(),user.id))
        other=self.store.register('device-other','other@example.com','strong-pass','strong-pass',
                                  device_token=device)
        self.store.delete_user(user.id)
        third=self.store.register('device-third','third@example.com','strong-pass','strong-pass',
                                  device_token=device)
        self.assertNotEqual(other.id,third.id)
        self.assertEqual(self.store.authenticate(other.login,'strong-pass'),other)

    def test_session_creation_lookup_and_revocation(self):
        user = self.store.register('valid-user', 'one@example.com', 'strong-pass', 'strong-pass')
        token = self.store.create_session(user.id)
        self.assertEqual(self.store.user_for_session(token), user)
        self.store.delete_session(token)
        self.assertIsNone(self.store.user_for_session(token))

    def test_session_is_renewed_when_application_starts(self):
        user = self.store.register('valid-user', 'one@example.com', 'strong-pass', 'strong-pass')
        with patch('auth.time.time', return_value=1_000):
            token = self.store.create_session(user.id)
        with patch('auth.time.time', return_value=2_000):
            self.assertEqual(self.store.user_for_session(token, renew=True), user)
        with sqlite3.connect(self.store.path) as connection:
            expires_at = connection.execute('SELECT expires_at FROM sessions').fetchone()[0]
        self.assertEqual(expires_at, 2_000 + SESSION_LIFETIME)

    def test_admin_role_is_returned_and_can_be_promoted(self):
        admin = self.store.register('admin-user', 'admin@example.com', 'strong-pass', 'strong-pass', role='admin')
        self.assertTrue(admin.public()['is_admin'])
        parent = self.store.register('parent-user', 'parent@example.com', 'strong-pass', 'strong-pass')
        self.store.set_role(parent.login, 'admin')
        self.assertEqual(self.store.authenticate(parent.login, 'strong-pass').role, 'admin')

    def test_password_verification_and_account_deletion(self):
        user = self.store.register('delete-user', 'delete@example.com', 'strong-pass', 'strong-pass')
        token = self.store.create_session(user.id)
        self.assertFalse(self.store.verify_password(user.id, 'wrong-pass'))
        self.assertTrue(self.store.verify_password(user.id, 'strong-pass'))
        with self.store._connect() as connection:
            connection.execute("INSERT INTO admin_audit(admin_user_id,target_user_id,target_login,action,details,created_at) VALUES (?,?,?,?,?,?)",
                               (99, user.id, user.login, 'ban', '{"reason":"personal data"}', 1))
        self.store.delete_user(user.id)
        self.assertIsNone(self.store.user_for_session(token))
        self.assertIsNone(self.store.authenticate('delete-user', 'strong-pass'))
        with self.store._connect() as connection:
            self.assertEqual(tuple(connection.execute('SELECT target_login,details FROM admin_audit').fetchone()),
                             ('[deleted]', '{}'))

    def test_admin_can_ban_search_revoke_sessions_and_audit_actions(self):
        admin = self.store.register('admin-user', 'admin@example.com', 'strong-pass', 'strong-pass', role='admin')
        parent = self.store.register('parent-user', 'parent@example.com', 'strong-pass', 'strong-pass')
        token = self.store.create_session(parent.id)
        page = self.store.list_users('PARENT', limit='bad', offset='bad')
        self.assertEqual(page['total'], 1)
        self.assertEqual(page['users'][0]['login'], 'parent-user')
        self.assertEqual(page['users'][0]['active_sessions'], 1)
        self.store.set_banned(parent.id, True, 'Нарушение правил')
        self.assertIsNone(self.store.user_for_session(token))
        self.assertIsNone(self.store.authenticate(parent.login, 'strong-pass'))
        self.assertEqual(self.store.authenticate_with_status(parent.login, 'strong-pass')[1], 'banned')
        with self.assertRaisesRegex(ValueError, 'Администраторские аккаунты'):
            self.store.set_banned(admin.id, True)
        self.store.set_banned(parent.id, False)
        self.assertEqual(self.store.authenticate(parent.login, 'strong-pass'), parent)
        token = self.store.create_session(parent.id)
        self.assertEqual(self.store.revoke_user_sessions(parent.id)['revoked_sessions'], 1)
        self.assertIsNone(self.store.user_for_session(token))
        self.store.record_admin_action(admin.id, parent.id, parent.login, 'ban', {'reason':'Проверка'})
        audit = self.store.admin_audit('bad')
        self.assertEqual(audit[0]['admin_login'], admin.login)
        self.assertEqual(audit[0]['details']['reason'], 'Проверка')


if __name__ == '__main__':
    unittest.main()
