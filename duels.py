"""Private, asynchronous fraction duels with deterministic, checked variants."""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from fractions import Fraction
from datetime import datetime, timedelta, timezone
from duel_topics import TOPICS, topic_cards
import hashlib
import json
import random
import re
import secrets
import time


SKILLS = ('Сравнение дробей', 'Равные дроби', 'Сложение дробей')
LEVELS = {'gentle': (1, 2), 'normal': (1, 2, 2, 2, 3), 'expert': (2, 3, 3)}
ROOM_PATTERN = re.compile(r'[A-Za-z0-9_-]{32}')
LIFETIME = 7 * 86400
PROGRESS_LIFETIME = 30 * 86400
WEEK = 7 * 86400
LEAGUES = ('Бронзовая', 'Серебряная', 'Золотая', 'Изумрудная')
PATHS = (('arithmetic', 'order', 'fractions'), ('spelling', 'grammar', 'stress'))
PASS_SCORE = 4


@dataclass(frozen=True)
class Question:
    prompt: str
    choices: tuple[str, ...]
    correct: int
    mistake: int
    explanation: str

    def public(self):
        return {'prompt': self.prompt, 'choices': self.choices}


def fraction_tasks(seed, seat, rounds=1):
    if rounds == 2:
        first = [fraction_tasks(seed, index) for index in (0, 1)]
        first_prompts = {question.prompt for group in first for question in group}
        next_seed = seed + 1
        while True:
            extra = [fraction_tasks(next_seed, index) for index in (0, 1)]
            if all(question.prompt not in first_prompts for group in extra for question in group):
                return first[seat] + extra[seat]
            next_seed += 1

    """Sample disjoint examples with the same skill and difficulty for both seats."""
    rng = random.Random(seed)
    compare = rng.sample([(n, d) for d in range(3, 9) for n in range(1, d - 1)], 2)[seat]
    equivalent = rng.sample([(n, d) for d in range(3, 8) for n in range(1, d)
                             if Fraction(n, d).denominator == d], 2)[seat]
    addition = rng.sample([(n, m, d) for d in range(5, 11) for n in range(1, d - 2)
                           for m in range(n, d - n)], 2)[seat]
    factor = rng.choice((2, 3))
    rng = random.Random(seed + seat + 1)

    n, d = compare
    left, right = f'{n}/{d}', f'{n + 1}/{d}'
    if rng.randrange(2):
        left, right = right, left
    good, wrong = (left, right) if Fraction(left) > Fraction(right) else (right, left)
    comparison_prompt = f'Какая дробь больше: {left} или {right}?'
    comparison_tip = 'Если знаменатели одинаковые, больше дробь с большим числителем.'

    n, d = equivalent
    equal_good = f'{n * factor}/{d * factor}'
    equal_wrong = f'{n}/{d * factor}'
    equal_other = f'{n * factor}/{d}'
    equal_prompt = f'Какая дробь равна {n}/{d}?'
    equal_tip = f'Умножь числитель и знаменатель на одно и то же число: здесь на {factor}.'

    n, m, d = addition
    sum_good = f'{n + m}/{d}'
    sum_wrong = f'{n + m}/{2 * d}'
    sum_other = f'{n + m + 1}/{d}'
    sum_prompt = f'Вычисли {n}/{d} + {m}/{d}.'
    sum_tip = 'У дробей с одинаковыми знаменателями сложи числители, а знаменатель оставь прежним.'

    questions = []
    for prompt, correct, mistake, other, tip in (
        (comparison_prompt, good, wrong, 'Они равны', comparison_tip),
        (equal_prompt, equal_good, equal_wrong, equal_other, equal_tip),
        (sum_prompt, sum_good, sum_wrong, sum_other, sum_tip),
    ):
        choices = [correct, mistake, other]
        rng.shuffle(choices)
        questions.append(Question(prompt, tuple(choices), choices.index(correct), choices.index(mistake), tip))
    return questions


def duel_tasks(topic, seed, seat, rounds=2):
    if topic == 'fractions':
        return fraction_tasks(seed, seat, rounds)
    rng = random.Random(seed + seat + 1)
    questions = []
    for prompt, correct, mistake, other, explanation in topic_cards(topic, seed, seat):
        choices = [correct, mistake, other]
        rng.shuffle(choices)
        questions.append(Question(prompt, tuple(choices), choices.index(correct), choices.index(mistake), explanation))
    return questions


def week_start(now):
    moscow = timezone(timedelta(hours=3))
    day = datetime.fromtimestamp(now, moscow).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((day - timedelta(days=day.weekday())).timestamp())


def simulated_answer(questions, level, rng):
    correct_positions = rng.sample(range(len(questions)), rng.choice(LEVELS[level]) * (len(questions) // len(SKILLS)))
    return [question.correct if index in correct_positions else question.mistake
            for index, question in enumerate(questions)]


def score_answers(questions, answers):
    return sum(question.correct == answer for question, answer in zip(questions, answers))


def answer_review(questions, answers, topic):
    return [
        {'skill': skill, 'prompt': question.prompt, 'correct': question.choices[question.correct],
         'picked': question.choices[answer], 'ok': question.correct == answer,
         'explanation': question.explanation}
        for skill, question, answer in zip(
            SKILLS * (len(questions) // len(SKILLS)) if topic == 'fractions' else [TOPICS[topic][1]] * len(questions),
            questions, answers)
    ]


def validate_room(room):
    if not isinstance(room, str) or not ROOM_PATTERN.fullmatch(room):
        raise DuelUnavailable('Ссылка на вызов неверная.')
    return room


class DuelUnavailable(ValueError):
    pass


class Duels:
    def __init__(self, connect):
        self.connect = connect
        with closing(connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fraction_duels (
                    id TEXT PRIMARY KEY,
                    seed INTEGER NOT NULL,
                    mode TEXT NOT NULL CHECK(mode IN ('friend', 'bot')),
                    opponent TEXT,
                    host TEXT NOT NULL,
                    guest TEXT,
                    host_answers TEXT,
                    guest_answers TEXT,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS duel_mastery (
                    user_id INTEGER NOT NULL,
                    topic TEXT NOT NULL,
                    PRIMARY KEY(user_id, topic)
                );
                CREATE TABLE IF NOT EXISTS duel_league (
                    user_id INTEGER PRIMARY KEY,
                    week INTEGER NOT NULL,
                    tier INTEGER NOT NULL,
                    previous_tier INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS fraction_duels_expiry ON fraction_duels(expires_at);
                CREATE TABLE IF NOT EXISTS fraction_duel_progress (
                    room_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    outcomes TEXT NOT NULL,
                    completed_at INTEGER NOT NULL,
                    PRIMARY KEY (room_id, user_id)
                );
                CREATE INDEX IF NOT EXISTS fraction_duel_progress_user
                   ON fraction_duel_progress(user_id, completed_at);
            """)
            with db:
                db.execute('BEGIN IMMEDIATE')
                columns = {row[1] for row in db.execute('PRAGMA table_info(fraction_duels)')}
                if 'rounds' not in columns:
                    db.execute('ALTER TABLE fraction_duels ADD COLUMN rounds INTEGER NOT NULL DEFAULT 1')
                if 'open_match' not in columns:
                    db.execute('ALTER TABLE fraction_duels ADD COLUMN open_match INTEGER NOT NULL DEFAULT 0')
                for table in ('fraction_duels', 'fraction_duel_progress'):
                    fields = {row[1] for row in db.execute(f'PRAGMA table_info({table})')}
                    if 'topic' not in fields:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN topic TEXT NOT NULL DEFAULT 'fractions'")
                db.execute('CREATE INDEX IF NOT EXISTS duel_progress_week ON fraction_duel_progress(completed_at)')
                db.execute("""
                    INSERT OR IGNORE INTO duel_mastery(user_id, topic)
                    SELECT user_id, topic FROM fraction_duel_progress
                    WHERE (SELECT SUM(value) FROM json_each(outcomes)) >=
                          (CASE WHEN json_array_length(outcomes)=3 THEN 2 ELSE 4 END)
                """)
                self._prune(db, int(time.time()))

    @staticmethod
    def device_key(device):
        return hashlib.sha256(device.encode()).hexdigest()

    @staticmethod
    def _prune(db, now):
        db.execute('DELETE FROM fraction_duels WHERE expires_at<=?', (now,))
        db.execute('DELETE FROM fraction_duel_progress WHERE completed_at<=?', (now - PROGRESS_LIFETIME,))

    @staticmethod
    def _load(db, room):
        row = db.execute('SELECT * FROM fraction_duels WHERE id=? AND expires_at>?',
                         (room, int(time.time()))).fetchone()
        if not row:
            raise DuelUnavailable('Вызов уже закончился. Можно начать новую дуэль.')
        return row

    def create(self, device, mode, level, model=None, *, topic='fractions'):
        if not isinstance(topic, str) or topic not in TOPICS:
            raise ValueError('Выбери тему дуэли.')
        if mode not in ('friend', 'bot'):
            raise ValueError('Выбери соперника.')
        if mode == 'bot' and (not isinstance(level, str) or level not in LEVELS):
            raise ValueError('Выбери уровень соперника.')
        room = secrets.token_urlsafe(24)
        seed = secrets.randbits(62)
        opponent = None
        guest_answers = None
        if mode == 'bot':
            questions = duel_tasks(topic, seed, 1)
            rng = random.SystemRandom()
            local_answers = simulated_answer(questions, level, rng)
            opponent = 'local'
            answers = model(questions, local_answers) if model else None
            if answers is not None:
                opponent = 'model'
            guest_answers = json.dumps(local_answers if answers is None else answers)
        now = int(time.time())
        with closing(self.connect()) as db, db:
            self._prune(db, now)
            db.execute("""
                INSERT INTO fraction_duels (id,seed,mode,opponent,host,guest_answers,expires_at,rounds,topic)
                VALUES (?,?,?,?,?,?,?,2,?)
            """, (room, seed, mode, opponent, device, guest_answers, now + LIFETIME, topic))
            return self._view(self._load(db, room), device)

    def match(self, device, topic):
        if not isinstance(topic, str) or topic not in TOPICS:
            raise ValueError('Выбери блок.')
        now = int(time.time())
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._prune(db, now)
            pending = db.execute("""
                SELECT * FROM fraction_duels
                WHERE open_match=1 AND topic=? AND guest IS NULL AND expires_at>?
                ORDER BY (host=?) DESC, expires_at, id LIMIT 1
            """, (topic, now, device)).fetchone()
            if pending:
                if pending['host'] != device:
                    db.execute('UPDATE fraction_duels SET guest=?,expires_at=? WHERE id=?',
                               (device, now + LIFETIME, pending['id']))
                return self._view(self._load(db, pending['id']), device)
            room = secrets.token_urlsafe(24)
            db.execute("""
                INSERT INTO fraction_duels(id,seed,mode,host,expires_at,rounds,topic,open_match)
                VALUES (?,?,'friend',?,?,2,?,1)
            """, (room, secrets.randbits(62), device, now + LIFETIME, topic))
            return self._view(self._load(db, room), device)

    def state(self, device, room):
        with closing(self.connect()) as db:
            return self._view(self._load(db, room), device)

    def join(self, device, room):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self._load(db, room)
            if device not in (row['host'], row['guest']):
                if row['mode'] != 'friend' or row['guest'] or row['open_match']:
                    raise DuelUnavailable('Все места в этой дуэли заняты.')
                db.execute('UPDATE fraction_duels SET guest=? WHERE id=?', (device, room))
                row = self._load(db, room)
            return self._view(row, device)

    def submit(self, device, room, answers, user_id=None):
        if not isinstance(answers, list) or any(type(answer) is not int or not 0 <= answer < 3 for answer in answers):
            raise ValueError('Выбери один ответ на каждое задание.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = self._load(db, room)
            seat = self._seat(row, device)
            if seat is None:
                raise DuelUnavailable('Сначала прими вызов.')
            if len(answers) != row['rounds'] * len(SKILLS):
                raise ValueError('Выбери один ответ на каждое задание.')
            column = ('host_answers', 'guest_answers')[seat]
            if row[column] is None:
                db.execute(f'UPDATE fraction_duels SET {column}=? WHERE id=?', (json.dumps(answers), room))
                if user_id is not None:
                    outcomes = [question.correct == answer
                                for question, answer in zip(duel_tasks(row['topic'], row['seed'], seat, row['rounds']), answers)]
                    db.execute("""
                        INSERT INTO fraction_duel_progress(room_id,user_id,outcomes,completed_at,topic)
                        VALUES (?,?,?,?,?) ON CONFLICT(room_id,user_id) DO NOTHING
                    """, (room, user_id, json.dumps(outcomes), int(time.time()), row['topic']))
                    if sum(outcomes) >= (PASS_SCORE if len(outcomes) == 6 else 2):
                        db.execute('INSERT OR IGNORE INTO duel_mastery VALUES (?,?)', (user_id, row['topic']))
                row = self._load(db, room)
            return self._view(row, device)

    def progress(self, user_id):
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT outcomes, topic FROM fraction_duel_progress WHERE user_id=? AND completed_at>?
            """, (user_id, int(time.time()) - PROGRESS_LIFETIME)).fetchall()
        scores = defaultdict(int)
        attempts = defaultdict(int)
        for row in rows:
            for index, correct in enumerate(json.loads(row['outcomes'])):
                skill = SKILLS[index % len(SKILLS)] if row['topic'] == 'fractions' else TOPICS[row['topic']][1]
                scores[skill] += correct
                attempts[skill] += 1
        return {'rounds': len(rows), 'skills': [{'title': title, 'correct': scores[title], 'total': attempts[title]}
                                               for title in attempts]}

    def path(self, user_id):
        with closing(self.connect()) as db:
            return [row['topic'] for row in db.execute(
                'SELECT topic FROM duel_mastery WHERE user_id=?', (user_id,))]

    def leaderboard(self, user_id):
        with closing(self.connect()) as db:
            rows = db.execute("""
                WITH points AS (
                    SELECT progress.user_id, SUM(answer.value * 10) AS xp
                    FROM fraction_duel_progress AS progress, json_each(progress.outcomes) AS answer
                    WHERE progress.completed_at >= ?
                    GROUP BY progress.user_id HAVING xp > 0
                ), ranked AS (
                    SELECT user_id, xp, RANK() OVER (ORDER BY xp DESC) AS place FROM points
                )
                SELECT user_id, xp, place FROM ranked ORDER BY place, user_id
            """, (week_start(time.time()),))
            leaders = []
            own = None
            for row in rows:
                item = {'place': row['place'], 'xp': row['xp'], 'is_you': row['user_id'] == user_id}
                if len(leaders) < 10:
                    leaders.append(item)
                if item['is_you']:
                    own = item
                if len(leaders) == 10 and own:
                    break
        return {'leaders': leaders, 'own': own}

    @staticmethod
    def _standings(db, start, tier, now):
        rows = db.execute("""
            SELECT p.user_id, SUM(answer.value * 10) AS xp
            FROM fraction_duel_progress AS p
            LEFT JOIN duel_league AS l ON l.user_id=p.user_id
            JOIN json_each(p.outcomes) AS answer
            WHERE p.completed_at >= ? AND p.completed_at < ?
              AND COALESCE(CASE WHEN l.week=? THEN l.tier
                                WHEN l.week>? THEN l.previous_tier ELSE l.tier END, 0)=?
            GROUP BY p.user_id HAVING xp > 0
            ORDER BY xp DESC, p.user_id
        """, (start, start + WEEK, start, start, tier)).fetchall()
        leaders = [{'user_id': row['user_id'], 'xp': row['xp'], 'training': False} for row in rows]
        rng = random.Random(start + tier)
        for slot in range(max(0, 8 - len(leaders))):
            pace = [rng.randrange(1 + tier, 5 + tier) * 10 for _ in range(21)]
            ticks = min(21, max(0, (now - start) // 28800))
            points = sum(pace[:ticks])
            leaders.append({'user_id': None, 'xp': points, 'training': True, 'slot': slot + 1})
        leaders.sort(key=lambda row: (-row['xp'], row['training']))
        for place, item in enumerate(leaders, 1):
            item['place'] = place
        return leaders

    def league(self, user_id):
        now = int(time.time())
        start = week_start(now)
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            saved = db.execute('SELECT week,tier FROM duel_league WHERE user_id=?', (user_id,)).fetchone()
            tier = saved['tier'] if saved else 0
            if not saved or saved['week'] < start:
                previous = tier
                past = self._standings(db, start - WEEK, tier, start - 1)
                if any(row['user_id'] == user_id for row in past[:3]):
                    tier = min(tier + 1, len(LEAGUES) - 1)
                db.execute("""
                    INSERT INTO duel_league(user_id,week,tier,previous_tier) VALUES (?,?,?,?)
                    ON CONFLICT(user_id) DO UPDATE SET week=excluded.week,tier=excluded.tier,
                                                       previous_tier=excluded.previous_tier
                """, (user_id, start, tier, previous))
            leaders = self._standings(db, start, tier, now)
        own = None
        for entry in leaders:
            entry['is_you'] = entry.pop('user_id') == user_id
            if entry['is_you']:
                own = entry
        return {'leaders': leaders[:10], 'own': own, 'league': LEAGUES[tier],
                'promotion': 3 if tier < len(LEAGUES) - 1 else 0, 'ends_at': start + WEEK}

    def remove_progress(self, user_id):
        with closing(self.connect()) as db, db:
            db.execute('DELETE FROM fraction_duel_progress WHERE user_id=?', (user_id,))
            db.execute('DELETE FROM duel_mastery WHERE user_id=?', (user_id,))
            db.execute('DELETE FROM duel_league WHERE user_id=?', (user_id,))

    @staticmethod
    def _seat(row, device):
        if device == row['host']:
            return 0
        if device == row['guest']:
            return 1
        return None

    @classmethod
    def _view(cls, row, device):
        seat = cls._seat(row, device)
        data = {'id': row['id'], 'mode': row['mode'], 'opponent': row['opponent'],
                'topic': row['topic'], 'topic_title': TOPICS[row['topic']][1],
                'open_match': bool(row['open_match'])}
        if seat is None:
            can_join = row['mode'] == 'friend' and not row['open_match'] and row['guest'] is None
            return {'state': 'invite', 'topic_title': data['topic_title']} if can_join else {'state': 'unavailable'}
        data['can_invite'] = seat == 0 and row['mode'] == 'friend' and not row['open_match'] and row['guest'] is None
        own, rival = ('host_answers', 'guest_answers') if seat == 0 else ('guest_answers', 'host_answers')
        questions = duel_tasks(row['topic'], row['seed'], seat, row['rounds'])
        if row[own] is None:
            return {**data, 'state': 'play', 'questions': [question.public() for question in questions]}
        if row[rival] is None:
            return {**data, 'state': 'waiting'}
        answers = json.loads(row[own])
        opponent_questions = duel_tasks(row['topic'], row['seed'], 1 - seat, row['rounds'])
        opponent_answers = json.loads(row[rival])
        return {
            **data, 'state': 'finished',
            'score': score_answers(questions, answers),
            'rival_score': score_answers(opponent_questions, opponent_answers),
            'total': len(questions),
            'review': answer_review(questions, answers, row['topic']),
            'bot_mistakes': [item for item in answer_review(opponent_questions, opponent_answers, row['topic'])
                             if not item['ok']] if row['mode'] == 'bot' else [],
        }
