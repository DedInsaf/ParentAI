const byId = id => document.getElementById(id);
const game = byId('game');
const error = byId('error');
const status = byId('status');
const progress = byId('progress');
const leaderboard = byId('leaderboard');
const screens = ['setup', 'invite', 'play', 'waiting', 'finished'];
let token;
let data;
let pending = false;
let timer;

const paths = {
  math: [['arithmetic', 'Устный счёт'], ['order', 'Порядок действий'], ['fractions', 'Дроби']],
  russian: [['spelling', 'ЖИ–ШИ, ЧА–ЩА, ЧУ–ЩУ'], ['grammar', 'Части речи'], ['stress', 'Ударение']],
};
let subject = 'math';
let selected;
let guest = true;
let passed = new Set();

function guestProgress() {
  try {
    const saved = JSON.parse(localStorage.getItem('adym-duel-path') || '[]');
    return Array.isArray(saved) ? saved : [];
  }
  catch { return []; }
}

function renderPath() {
  const blocks = paths[subject];
  const firstOpen = blocks.findIndex(([topic]) => !passed.has(topic));
  const openIndex = firstOpen === -1 ? blocks.length - 1 : firstOpen;
  if (!blocks.slice(0, openIndex + 1).some(([topic]) => topic === selected)) {
    selected = blocks[openIndex][0];
  }
  document.querySelectorAll('[data-subject]').forEach(button =>
    button.setAttribute('aria-pressed', String(button.dataset.subject === subject)));
  byId('path-blocks').replaceChildren(...blocks.map(([topic, title], index) => {
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.disabled = index > openIndex;
    button.className = 'path-node';
    button.setAttribute('aria-pressed', String(selected === topic));
    const name = document.createElement('strong');
    name.textContent = title;
    const state = document.createElement('small');
    state.textContent = passed.has(topic) ? 'Пройден' : button.disabled ? 'Закрыт' : 'Доступен';
    button.append(name, state);
    button.addEventListener('click', () => { selected = topic; renderPath(); });
    li.append(button);
    return li;
  }));
}

async function loadPath() {
  const result = await request('duels/path', {});
  guest = result.guest;
  passed = new Set(guest ? guestProgress() : result.passed);
  renderPath();
}

async function request(path, payload) {
  let response;
  try {
    response = await fetch('/api/' + path, {
      method: payload ? 'POST' : 'GET',
      cache: 'no-store',
      signal: AbortSignal.timeout(16000),
      ...(payload ? {
        headers: {'Content-Type': 'application/json', 'X-App-Token': token},
        body: JSON.stringify(payload),
      } : {}),
    });
  } catch {
    throw new Error('Сервис не ответил. Проверь подключение и попробуй снова.');
  }
  let value;
  try {
    value = await response.json();
  } catch {
    throw new Error('Не удалось получить ответ сервиса.');
  }
  if (!response.ok) {
    const failure = new Error(value.error || 'Не удалось продолжить дуэль.');
    failure.status = response.status;
    throw failure;
  }
  return value;
}

function view(name) {
  for (const id of screens) byId(id).hidden = id !== name;
  byId(name + '-title').focus();
}

function notice(message = '') {
  error.textContent = message;
  error.hidden = !message;
}

async function action(callback, message = '') {
  if (pending) return;
  pending = true;
  status.textContent = message;
  notice();
  game.setAttribute('aria-busy', 'true');
  const controls = [...game.querySelectorAll('button')].filter(button => !button.disabled);
  for (const button of controls) button.disabled = true;
  try {
    return await callback();
  } catch (failure) {
    notice(failure.message);
  } finally {
    pending = false;
    game.setAttribute('aria-busy', 'false');
    status.textContent = '';
    for (const button of controls) button.disabled = false;
  }
}

function renderQuestions(questions) {
  byId('questions').replaceChildren(...questions.map((question, index) => {
    const field = document.createElement('fieldset');
    field.className = 'duel-question';
    const legend = document.createElement('legend');
    legend.textContent = `${index + 1}. ${question.prompt}`;
    const list = document.createElement('div');
    list.className = 'choice-list';
    question.choices.forEach((choice, choiceIndex) => {
      const label = document.createElement('label');
      label.className = 'choice';
      const input = document.createElement('input');
      input.name = 'question-' + index;
      input.type = 'radio';
      input.value = choiceIndex;
      input.required = true;
      label.append(input, document.createTextNode(choice));
      list.append(label);
    });
    field.append(legend, list);
    return field;
  }));
}

function reviewRow(item) {
  const row = document.createElement('li');
  const title = document.createElement('strong');
  title.textContent = `${item.ok ? 'Верно' : 'Стоит повторить'} · ${item.skill}`;
  const detail = document.createElement('p');
  detail.textContent = item.ok
    ? `${item.prompt} Ответ — ${item.correct}.`
    : `${item.prompt} Выбран ответ ${item.picked}. Верный ответ — ${item.correct}.`;
  row.append(title, detail);
  if (!item.ok) {
    const tip = document.createElement('p');
    tip.className = 'tip';
    tip.textContent = item.explanation;
    row.append(tip);
  }
  return row;
}

function roomLink(kind, id) {
  const url = kind === 'invite' ? new URL('https://duel.adym.ru/') : new URL(location.pathname, location.origin);
  url.hash = new URLSearchParams({[kind]: id}).toString();
  return url.href;
}

function show(next) {
  clearTimeout(timer);
  data = next;
  byId('share').hidden = !data?.can_invite;
  if (data?.can_invite) {
    byId('share-url').value = roomLink('invite', data.id);
    byId('copy-status').textContent = 'Приглашение действует 7 дней.';
  }
  if (!data || data.state === 'unavailable') {
    renderPath();
    view('setup');
    if (data) notice('Все места в этой дуэли заняты. Можно начать свою.');
    return;
  }
  if (data.state === 'play') {
    byId('play-topic').textContent = data.topic_title ?? '';
    renderQuestions(data.questions);
  }
  if (data.state === 'finished') {
    byId('finished-title').textContent = data.score === data.rival_score
      ? 'Ничья!'
      : data.score > data.rival_score ? 'Ты победил!' : 'В этот раз победил соперник';
    byId('own-score').textContent = `${data.score} из ${data.total}`;
    byId('opponent-label').textContent = data.mode === 'friend' ? 'Друг' : 'Соперник';
    byId('opponent-score').textContent = `${data.rival_score} из ${data.total}`;
    byId('review-list').replaceChildren(...data.review.map(reviewRow));
    byId('bot-review').hidden = !data.bot_mistakes?.length;
    byId('bot-review-list').replaceChildren(...(data.bot_mistakes || []).map(reviewRow));
    if (next.score >= Math.ceil(next.total * 2 / 3)) {
      passed.add(next.topic);
      if (guest) {
        try { localStorage.setItem('adym-duel-path', JSON.stringify([...passed])); } catch {}
      }
      const track = Object.keys(paths).find(key => paths[key].some(([topic]) => topic === next.topic));
      if (track) subject = track;
      selected = undefined;
    }
    const nextTopic = paths[subject].find(([topic]) => !passed.has(topic));
    byId('next-block').hidden = !nextTopic || nextTopic[0] === next.topic ||
      next.score < Math.ceil(next.total * 2 / 3);
    if (progress.open) void loadProgress();
    if (leaderboard.open) void loadLeaderboard();
  }
  if (data.state === 'waiting') {
    byId('waiting-copy').textContent = data.open_match
      ? 'Ответы сохранены. Результат появится здесь, когда другой игрок завершит этот блок.'
      : 'Когда друг закончит, здесь появятся оба результата.';
  }
  view(data.state);
  if (data.state === 'waiting') schedulePoll();
}

function schedulePoll() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    if (data?.state !== 'waiting') return;
    if (pending || document.hidden) return schedulePoll();
    const id = data.id;
    try {
      const updated = await request('duels/state', {id});
      if (data?.id !== id) return;
      if (updated.state !== 'waiting') show(updated);
      else schedulePoll();
    } catch (failure) {
      if (data?.id !== id) return;
      if (failure.status === 404) {
        home();
        notice(failure.message);
      } else {
        schedulePoll();
      }
    }
  }, 6500);
}

async function loadProgress() {
  const label = byId('progress-status');
  try {
    const value = await request('duels/progress', {});
    label.textContent = value.rounds ? `Раундов за последние 30 дней — ${value.rounds}`
      : 'Здесь появятся итоги после первого раунда.';
    byId('progress-list').replaceChildren(...value.skills.filter(skill => skill.total).map(skill => {
      const row = document.createElement('li');
      row.textContent = `${skill.title} — ${skill.correct} из ${skill.total}`;
      return row;
    }));
  } catch (failure) {
    label.textContent = failure.message;
  }
}

function home() {
  history.replaceState(null, '', location.pathname);
  notice();
  show(null);
}

function enter(next) {
  history.replaceState(null, '', roomLink('duel', next.id));
  show(next);
}

async function loadLeaderboard() {
  const label = byId('leaderboard-status');
  const list = byId('leaderboard-list');
  const login = byId('leaderboard-login');
  try {
    const {leaders, own, league, promotion} = await request('duels/league', {});
    byId('league-title').textContent = league + ' лига';
    login.hidden = true;
    label.textContent = own ? `Твоё место — ${own.place}. Твои очки — ${own.xp} XP.`
      : 'Верные ответы в дуэлях добавят тебя в рейтинг.';
    if (promotion) label.textContent += ` Первые ${promotion} места переходят выше.`;
    list.replaceChildren(...leaders.map(entry => {
      const row = document.createElement('li');
      row.value = entry.place;
      row.textContent = `${entry.is_you ? 'Ты' : entry.training ? `Соперник ${entry.slot} · тренировка` : 'Игрок'} · ${entry.xp} XP`;
      return row;
    }));
  } catch (failure) {
    list.replaceChildren();
    login.hidden = failure.status !== 401;
    label.textContent = login.hidden ? failure.message : 'Войди, чтобы увидеть рейтинг и зарабатывать XP.';
  }
}

function create(mode, topic = selected) {
  const level = 'normal';
  return action(async () => {
    enter(await request('duels/create', {mode, level, topic, path: mode !== 'friend' && !data}));
  }, 'Готовим задания…');
}

let inviteId;
for (const button of document.querySelectorAll('[data-subject]')) {
  button.addEventListener('click', () => { subject = button.dataset.subject; selected = undefined; renderPath(); });
}
byId('create-match').addEventListener('click', () => create('match'));
byId('next-block').addEventListener('click', home);
byId('create-friend').addEventListener('click', () => create('friend'));
byId('create-bot').addEventListener('click', () => create('bot'));
byId('join').addEventListener('click', () => action(async () => {
  enter(await request('duels/join', {id: inviteId}));
}, 'Открываем вызов…'));
byId('answer-form').addEventListener('submit', event => {
  event.preventDefault();
  const values = new FormData(event.currentTarget);
  const answers = data.questions.map((_, index) => Number(values.get('question-' + index)));
  void action(async () => show(await request('duels/submit', {id: data.id, answers})), 'Проверяем ответы…');
});
byId('refresh').addEventListener('click', () => action(async () => {
  const updated = await request('duels/state', {id: data.id});
  if (updated.state !== 'waiting') show(updated);
}, 'Проверяем результат…'));
byId('rematch').addEventListener('click', () => create(data.open_match ? 'match' : data.mode, data.topic));
byId('copy').addEventListener('click', async () => {
  const field = byId('share-url');
  try {
    await navigator.clipboard.writeText(field.value);
    byId('copy-status').textContent = 'Ссылка скопирована.';
  } catch {
    field.focus();
    field.select();
    byId('copy-status').textContent = 'Ссылка выделена. Скопируй её вручную.';
  }
});
for (const button of document.querySelectorAll('[data-home]')) button.addEventListener('click', home);
leaderboard.addEventListener('toggle', () => { if (leaderboard.open) void loadLeaderboard(); });
progress.addEventListener('toggle', () => { if (progress.open) void loadProgress(); });

try {
  const session = await request('session');
  token = session.token;
  progress.hidden = !session.user?.legal_current;
  await loadPath();
  byId('create-match').disabled = byId('create-friend').disabled = byId('create-bot').disabled = false;
  const params = new URLSearchParams(location.hash.slice(1));
  const query = new URLSearchParams(location.search);
  inviteId = params.get('invite') || query.get('invite');
  const room = inviteId || params.get('duel') || query.get('duel');
  if (room) {
    try {
      const next = await request('duels/state', {id: room});
      if (next.state === 'invite') {
        inviteId = room;
        byId('invite-topic').textContent = next.topic_title ?? '';
        view('invite');
      } else {
        show(next);
      }
    } catch (failure) {
      home();
      notice(failure.message);
    }
  } else if (new URLSearchParams(location.search).get('opponent') === 'bot') {
    history.replaceState(null, '', location.pathname);
    await create('bot');
  }
} catch (failure) {
  notice(failure.message);
} finally {
  game.setAttribute('aria-busy', 'false');
}
