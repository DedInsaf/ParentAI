from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from http.client import HTTPResponse
from http.cookies import SimpleCookie
from io import BytesIO
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from duels import Duels, DuelUnavailable, TOPICS, duel_tasks, fraction_tasks
from runtime import Runtime
from server import AppServer, Handler
from usage import UsageStore


class MemorySocket:
    def __init__(self, content):
        self.content = content
        self.written = bytearray()

    def makefile(self, _mode, *_args):
        return BytesIO(self.content)

    def sendall(self, value):
        self.written.extend(value)

    def settimeout(self, _seconds):
        pass


class DuelTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.usage = UsageStore(Path(temporary.name) / 'usage.sqlite3')
        self.store = Duels(self.usage._connect)

    def rooms_seed(self, room):
        with self.usage._connect() as db:
            return db.execute('SELECT seed FROM fraction_duels WHERE id=?', (room,)).fetchone()[0]

    def test_fraction_variants_are_distinct_with_one_correct_choice(self):
        for seed in range(75):
            first, second = [fraction_tasks(seed, seat, 2) for seat in (0, 1)]
            self.assertEqual(len({card.prompt for card in first + second}), 12)
            for left, right in zip(first, second):
                self.assertNotEqual(left.prompt, right.prompt)
                for card in (left, right):
                    self.assertEqual(len(set(card.choices)), 3)
                    self.assertNotEqual(card.correct, card.mistake)
                    if 'Какая дробь' not in card.prompt or 'равна' in card.prompt:
                        self.assertEqual(len({Fraction(choice) for choice in card.choices}), 3)

    def test_friend_duel_resumes_after_restart_and_locks_first_answers(self):
        host = self.store.create('host', 'friend', None)
        room = host['id']
        self.assertEqual(self.store.state('guest', room), {'state': 'invite', 'topic_title': 'Дроби'})
        self.assertTrue(host['can_invite'])
        self.assertNotIn('correct', str(host['questions']))
        self.store.join('guest', room)
        with self.assertRaises(DuelUnavailable):
            self.store.join('third', room)
        seed = self.rooms_seed(room)
        correct = [q.correct for q in fraction_tasks(seed, 0, 2)]
        waiting = self.store.submit('host', room, correct, user_id=35)
        self.assertEqual(waiting['state'], 'waiting')
        self.assertNotIn('score', waiting)
        restored = Duels(self.usage._connect)
        self.assertEqual(restored.state('host', room)['state'], 'waiting')
        restored.submit('host', room, [(choice + 1) % 3 for choice in correct], user_id=35)
        mistakes = [q.mistake for q in fraction_tasks(seed, 1, 2)]
        guest = restored.submit('guest', room, mistakes)
        self.assertEqual((guest['score'], guest['rival_score']), (0, 6))
        self.assertEqual(restored.state('host', room)['score'], 6)
        self.assertEqual(restored.progress(35)['rounds'], 1)
        self.assertTrue(all(skill['correct'] == 2 for skill in restored.progress(35)['skills']))
        restored.remove_progress(35)
        self.assertEqual(restored.progress(35)['rounds'], 0)

    def test_two_invitations_cannot_claim_one_open_seat(self):
        room = self.store.create('host', 'friend', None)['id']

        def join(device):
            try:
                return self.store.join(device, room)['state']
            except DuelUnavailable:
                return 'unavailable'

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(join, ['guest1', 'guest2']))
        self.assertCountEqual(outcomes, ['play', 'unavailable'])

    def test_easy_opponent_can_win_draw_and_lose_without_reading_player_answers(self):
        for expected in ('win', 'draw', 'lose'):
            with self.subTest(expected=expected):
                room = self.store.create('host', 'bot', 'gentle')['id']
                seed = self.rooms_seed(room)
                with self.usage._connect() as db:
                    initial = db.execute('SELECT guest_answers FROM fraction_duels WHERE id=?',
                                         (room,)).fetchone()[0]
                rival_score = sum(answer == task.correct
                                  for answer, task in zip(json.loads(initial), fraction_tasks(seed, 1, 2)))
                self.assertIn(rival_score, (2, 4))
                correct_count = {'win': 6, 'draw': rival_score, 'lose': 0}[expected]
                answers = [task.correct if i < correct_count else task.mistake
                           for i, task in enumerate(fraction_tasks(seed, 0, 2))]
                result = self.store.submit('host', room, answers)
                self.assertEqual(result['score'], correct_count)
                self.assertEqual(result['rival_score'], rival_score)
                self.assertEqual(len(result['bot_mistakes']), 6 - rival_score)

    def test_existing_three_question_room_can_finish(self):
        room = self.store.create('host', 'friend', None)['id']
        with self.usage._connect() as db:
            db.execute('UPDATE fraction_duels SET rounds=1 WHERE id=?', (room,))
        self.assertEqual(len(self.store.join('guest', room)['questions']), 3)
        self.store.submit('host', room, [0, 0, 0])
        result = self.store.submit('guest', room, [0, 0, 0], user_id=35)
        self.assertEqual(result['total'], 3)
        self.assertTrue(all(skill['total'] == 1 for skill in self.store.progress(35)['skills']))

    def test_every_topic_plays_with_a_friend_and_counts_xp_once(self):
        for topic in TOPICS:
            host = self.store.create('host', 'friend', None, topic=topic)
            room = host['id']
            guest = self.store.join('guest', room)
            prompts = {card['prompt'] for card in host['questions'] + guest['questions']}
            self.assertEqual(len(prompts), 12)
            seed = self.rooms_seed(room)
            for seat, device in enumerate(('host', 'guest')):
                answers = [item.correct for item in duel_tasks(topic, seed, seat)]
                self.store.submit(device, room, answers, user_id=seat + 32)
                self.store.submit(device, room, answers, user_id=seat + 32)
        standings = self.store.leaderboard(32)
        self.assertEqual(standings['own'], {'place': 1, 'xp': 60 * len(TOPICS), 'is_you': True})
        self.assertEqual(len(standings['leaders']), 2)
        with patch('duels.time.time', return_value=time.time() + 7 * 86400):
            self.assertEqual(self.store.leaderboard(32), {'leaders': [], 'own': None})

    def test_path_matchmaking_and_promotion(self):
        from duels import WEEK, week_start
        start = week_start(time.time())
        with patch('duels.time.time', return_value=start + 1):
            match = self.store.match('first', 'arithmetic')
            self.assertEqual(self.store.match('first', 'arithmetic')['id'], match['id'])
            self.assertEqual(self.store.match('second', 'arithmetic')['id'], match['id'])
            self.assertFalse(match['can_invite'])
            self.assertEqual(self.store.path(45), [])
            answers = [card.correct for card in duel_tasks('arithmetic', self.rooms_seed(match['id']), 0)]
            self.store.submit('first', match['id'], answers, user_id=45)
            self.assertEqual(self.store.path(45), [])
            for _ in range(20):
                room = self.store.create('first', 'bot', 'normal', topic='arithmetic')['id']
                answers = [card.correct for card in duel_tasks('arithmetic', self.rooms_seed(room), 0)]
                self.store.submit('first', room, answers, user_id=45)
            self.assertEqual(self.store.league(45)['own']['place'], 1)
            self.assertTrue(any(entry['training'] for entry in self.store.league(45)['leaders']))
        with patch('duels.time.time', return_value=start + WEEK + 1):
            self.assertEqual(self.store.league(45)['league'], 'Серебряная')
            self.assertEqual(self.store.league(45)['league'], 'Серебряная')
            self.assertEqual(self.store.league(46)['league'], 'Бронзовая')

    def test_learn_is_independent_and_idempotent(self):
        from duels import PATHS
        for track in PATHS:
            for topic in track:
                state = self.store.learn('a', 3, topic)
                room = state['id']
                with self.usage._connect() as db:
                    seed = db.execute('SELECT seed FROM duel_lessons WHERE id=?', (room,)).fetchone()[0]
                for index, task in enumerate(duel_tasks(topic, seed, 0)):
                    self.assertEqual(len(set(task.choices)), 3)
                    self.assertEqual(state['question']['prompt'], task.prompt)
                    self.assertNotIn('correct', state['question'])
                    args = ('a', 3, topic, room, index, task.correct if index < 4 else task.mistake)
                    state = self.store.learn(*args)
                    self.assertEqual(state, self.store.learn(*args))
                self.assertTrue(state['passed'])
                self.assertEqual(state['score'], 4)
                self.assertIn(topic, self.store.path(3))
        self.assertEqual(self.store.progress(3)['rounds'], 0)
        with self.assertRaises(ValueError):
            self.store.learn('a', 4, 'order')

    def test_quota_timeouts_and_repeated_join(self):
        from duels import DAILY
        now = int(time.time()) // 86400 * 86400
        with patch('duels.time.time', return_value=now):
            for plan, count in DAILY.items():
                quota = (plan, count)
                for i in range(count or 7):
                    self.store.create(plan, 'bot', 'normal', quota=quota)
                if count:
                    with self.assertRaises(ValueError):
                        self.store.match(plan, 'order', quota)
            host = self.store.create('h', 'friend', None, quota=('h', 1))
            room = host['id']
            for _ in range(2):
                self.assertEqual(self.store.join('g', room, ('g', 1))['seconds_left'], 300)
            self.assertEqual(self.store.quota(('g', 1))['remaining'], 0)
            self.assertEqual(self.store.submit('h', room, [0]*6)['state'], 'waiting')
        with patch('duels.time.time', return_value=now+300):
            self.assertEqual(self.store.submit('g', room, [0]*6)['state'], 'expired')
            self.assertTrue(self.store.state('h', room)['timed_out'])
        with patch('duels.time.time', return_value=now+21*3600):
            self.assertEqual(self.store.quota(('g', 1))['remaining'], 1)

    def test_quick_pair_or_practice(self):
        host = self.store.match('one', 'add', ('one', 1))
        guest = self.store.match('two', 'add', ('two', 1), quick=True)
        self.assertEqual(guest['id'], host['id'])
        solo = self.store.match('three', 'add', ('three', 1), quick=True)
        self.assertEqual(solo['mode'], 'bot')
        self.assertTrue(solo['name'])
        self.assertEqual(self.store.quota(('three', 1))['remaining'], 0)

    def test_expired_link_no_longer_works(self):
        room = self.store.create('host', 'friend', None)['id']
        with patch('duels.time.time', return_value=time.time() + 8 * 86400):
            with self.assertRaises(DuelUnavailable):
                self.store.join('guest', room)


class DuelApiTests(unittest.TestCase):
    def test_guest_route_and_authenticated_model_use_same_score_bounds(self):
        with tempfile.TemporaryDirectory() as path:
            runtime = Runtime(path)
            self.addCleanup(runtime.close)
            with patch.object(AppServer, 'server_bind', lambda server: setattr(server, 'server_port', 8768)), \
                    patch.object(AppServer, 'server_activate'):
                server = AppServer(runtime, warm_speech=False, bind='127.0.0.1',
                                   public_origin='http://127.0.0.1:8768')
            try:
                tutor = Mock(model='local-test')
                tutor.public_status.return_value = {'enabled': True}
                tutor.duel_mistakes.side_effect = lambda tasks: ([0] * len(tasks), {})
                server.tutor = tutor
                with patch('auth.PASSWORD_ITERATIONS', 1000):
                    user = server.auth.register('player', 'player@example.org', 'password-123',
                                                'password-123', telegram_username='@test_contact')
                account = 'parentai_session=' + server.auth.create_session(user.id)

                def send(path, payload=None, cookie=None):
                    body = json.dumps(payload).encode() if payload is not None else b''
                    method = 'POST' if payload is not None else 'GET'
                    lines = [f'{method} {path} HTTP/1.0', 'Host: 127.0.0.1:8768',
                             f'Origin: {server.origin}', f'X-App-Token: {server.token}',
                             f'Content-Length: {len(body)}']
                    if cookie:
                        lines.append(f'Cookie: {cookie}')
                    request = MemorySocket(('\r\n'.join(lines) + '\r\n\r\n').encode() + body)
                    Handler(request, ('127.0.0.1', 12345), server)
                    with HTTPResponse(MemorySocket(request.written)) as response:
                        response.begin()
                        content = response.read()
                        return response.status, content, response.headers

                self.assertEqual(send('/duel.html')[0], 200)
                cookie = SimpleCookie(send('/api/session')[2]['Set-Cookie'])['adym_device']
                device = f'adym_device={cookie.value}'
                create = {'mode': 'bot', 'level': 'gentle'}
                code, payload, _ = send('/api/duels/create', create, device)
                self.assertEqual(code, 201)
                self.assertEqual(json.loads(payload)['opponent'], 'local')
                tutor.duel_mistakes.assert_not_called()
                code, payload, _ = send('/api/duels/create', create, f'{device}; {account}')
                self.assertEqual(code, 201)
                model_room = json.loads(payload)
                self.assertEqual(model_room['opponent'], 'model')
                tutor.duel_mistakes.assert_called_once()
                _, payload, _ = send('/api/duels/submit', {
                    'id': model_room['id'], 'answers': [0] * 6,
                }, f'{device}; {account}')
                final = json.loads(payload)
                self.assertEqual(final['state'], 'finished')
                self.assertIn(final['rival_score'], (2, 4))
                self.assertEqual(len(final['bot_mistakes']), 6 - final['rival_score'])
                self.assertEqual(send('/api/duels/progress', {}, device)[0], 401)
                self.assertEqual(server.duels.progress(user.id)['rounds'], 1)
            finally:
                server.server_close()


if __name__ == '__main__':
    unittest.main()
