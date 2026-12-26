const byId = id => document.getElementById(id);
const game = byId('game');
const error = byId('error');
const status = byId('status');
const progress = byId('progress');
const leaderboard = byId('leaderboard');
const screens = ['setup', 'lesson', 'invite', 'play', 'waiting', 'finished'];
let token;
let data;
let pending = false;
let timer;

let courses = {};
let subject = 'math';
let guest = true;
let passed = new Set();
let tab = 'route';
let selected;
let countdown;
let quota;
let lesson;
let streak = 0;
let chapter;
const chapterSize = 5;
const chapterTitles = {
  math: ['Счёт и дроби','Измерения и покупки','Считаем по частям','Числа и уравнения','Движение и меры','От календаря до среднего','Доли и проценты'],
  russian: ['Слова и звуки','От значения к письму','Буквы и приставки','Как устроено слово','Глаголы и предложения','Алфавит'],
};
byId('chapter').onchange = event => {
  chapter = Number(event.target.value);
  renderPath();
};

function renderPath() {
  const blocks = Object.entries(courses[subject]);
  const first = blocks.findIndex(([id]) => !passed.has(id));
  const open = first < 0 ? blocks.length - 1 : first;
  const currentChapter = Math.floor(open / chapterSize);
  chapter ??= currentChapter;
  const chapterOptions = chapterTitles[subject].map((name,index) => {
    const label = (index+1) + ' · ' + name + (index === currentChapter ? ' ★' : '');
    return new Option(label, index);
  });
  byId('chapter').replaceChildren(...chapterOptions);
  byId('chapter').value = chapter;
  const [topic, [title]] = blocks[open];
  byId('count').textContent = 'Пройдено ' + blocks.filter(([id]) => passed.has(id)).length + ' из ' + blocks.length;
  byId('current').textContent = title;
  byId('continue').textContent = first < 0 ? 'Повторить →' : 'Начать урок →';
  byId('continue').onclick = () => explain(topic);
  byId('continue').disabled = false;
  document.querySelectorAll('[data-subject]').forEach(button =>
    button.setAttribute('aria-pressed', String(button.dataset.subject === subject)));
  byId('topic').replaceChildren(...chapterTitles[subject].map((name,i) => {
    const group = document.createElement('optgroup');
    group.label = name;
    for (const [id,[title]] of blocks.slice(i*chapterSize,(i+1)*chapterSize)) group.append(new Option(title,id));
    return group;
  }));
  byId('topic').value = courses[subject][selected] ? selected : topic;
  byId('path-blocks').replaceChildren(...blocks.slice(chapter*chapterSize, (chapter+1)*chapterSize).map(([id, [name]], offset) => {
    const index = chapter*chapterSize + offset;
    const li = document.createElement('li');
    const button = document.createElement('button');
    button.disabled = index > open;
    button.className = passed.has(id) ? 'done' : index === first ? 'active' : '';
    const coin = document.createElement('span');
    coin.textContent = passed.has(id) ? '✓' : index === first ? '★' : index + 1;
    const label = document.createElement('strong');
    label.textContent = name;
    const hint = document.createElement('small');
    hint.textContent = passed.has(id) ? 'Повторить' : index === first ? 'Начать урок' : 'Закрыто';
    label.append(hint);
    button.append(coin, label);
    button.onclick = () => explain(id);
    li.append(button);
    return li;
  }));
  byId('balance').textContent = quota.limit === null ? 'Без ограничения числа дуэлей' :
    (guest ? 'Гость · ' : '') + 'Осталось сегодня: ' + quota.remaining + ' из ' + quota.limit;
  for (const id of ['create-match','create-friend','create-bot']) byId(id).disabled = quota.remaining === 0;
}

function explain(id) {
  byId('praise').hidden = true;
  selected = id;
  const [name, rule, example] = courses[subject][id];
  byId('step').textContent = 'Разбираемся вместе';
  byId('lesson-title').textContent = name;
  byId('rule').textContent = rule;
  byId('example').textContent = example;
  byId('answers').replaceChildren();
  byId('feedback').textContent = '';
  const next = byId('advance');
  next.hidden = false;
  next.textContent = 'Попробовать';
  next.onclick = () => action(async () => {
    lesson = await request('duels/learn', {topic: id});
    ask();
  });
  view('lesson');
}

function ask() {
  const next = byId('advance');
  next.hidden = true;
  byId('step').textContent = 'Задание ' + (lesson.index + 1) + ' из 6';
  byId('lesson-title').textContent = lesson.question.prompt;
  for (const id of ['rule', 'example', 'feedback']) byId(id).textContent = '';
  const list = byId('answers');
  list.replaceChildren(...lesson.question.choices.map((choice, answer) => {
    const option = document.createElement('button');
    option.textContent = choice;
    option.className = 'secondary';
    option.onclick = () => action(async () => {
      lesson = await request('duels/learn', {topic:selected, id:lesson.id, index:lesson.index, answer});
      const fb = lesson.feedback;
      for (const item of list.children) {
        item.disabled = true;
        if (item.textContent === fb.correct) item.className = 'correct';
        else if (item === option) item.className = 'incorrect';
      }
      byId('feedback').textContent = (fb.ok ? 'Верно! ' : 'Правильный ответ — ' + fb.correct + '. ') + fb.explanation;
      next.hidden = false;
      next.textContent = lesson.question ? 'Дальше →' : 'Посмотреть итог';
      next.onclick = lesson.question ? ask : finishLesson;
      if (lesson.passed) {
        passed.add(selected);
        chapter = undefined;
        if (guest) {
          try { localStorage.setItem('adym-duel-path', JSON.stringify([...passed])); } catch {}
        }
        renderPath();
      }
      next.focus();
    });
    return option;
  }));
  byId('lesson-title').focus();
}

function finishLesson() {
  streak = lesson.passed ? streak + 1 : 0;
  const perfect = lesson.score === 6;
  const praise = byId('praise');
  praise.hidden = !lesson.passed;
  if (lesson.passed) {
    const phrase = perfect ? 'Все шесть верно! Отличная работа!' :
      ['У тебя получилось!', 'Здорово! Ещё одна тема освоена.', 'Так держать!'][streak % 3];
    byId('cheer').textContent = phrase + (streak > 1 ? ' Уроков подряд — ' + streak + '!' : '');
    praise.classList.toggle('perfect', perfect);
  }
  window.scrollTo(0,0);
  const nextId = Object.keys(courses[subject]).find(id => !passed.has(id));
  byId('step').textContent = 'Верных ответов: ' + lesson.score + ' из 6';
  byId('lesson-title').textContent = lesson.passed ? 'Урок пройден!' : 'Давай ещё раз';
  byId('answers').replaceChildren();
  byId('feedback').textContent = lesson.passed
    ? nextId ? 'Дальше — ' + courses[subject][nextId][0] : 'Все уроки по предмету пройдены!'
    : 'Для следующего урока нужно 4 верных ответа. Повтори правило и попробуй ещё раз.';
  const next = byId('advance');
  next.textContent = !lesson.passed ? 'Повторить урок' : nextId ? 'Следующий урок →' : 'К дуэлям';
  next.onclick = () => !lesson.passed ? explain(selected) : nextId ? explain(nextId) : switchTab('arena');
}

function switchTab(target) {
  if (pending) return;
  tab = target;
  home();
}

function panel() {
  byId('setup-title').textContent = tab === 'route' ? 'Мой маршрут' : 'Дуэли';
  byId('setup').hidden = tab === 'rating';
  leaderboard.hidden = tab !== 'rating';
  byId('route').hidden = tab !== 'route';
  byId('arena').hidden = tab !== 'arena';
  progress.hidden = guest || tab !== 'rating';
  document.querySelectorAll('[data-tab]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.tab === tab)));
  if (tab === 'rating') void loadLeaderboard();
}

async function loadPath() {
  const result = await request('duels/path', {});
  courses = result.courses;
  guest = result.guest;
  quota = result.quota;
  passed = new Set(result.passed);
  if (guest) {
    try {
      const saved = JSON.parse(localStorage.getItem('adym-duel-path') || '[]');
      if (Array.isArray(saved)) passed = new Set(saved);
    } catch {}
  }
  renderPath();
}

function startClock(seconds) {
  const clock = byId('clock');
  clock.textContent = '';
  if (!seconds) return;
  const end = Date.now() + seconds * 1000;
  function tick() {
    const left = Math.ceil((end-Date.now()) / 1000);
    if (left <= 0) {
      if (!pending) show({state:'expired'});
      return;
    }
    clock.textContent = Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0');
  }
  tick();
  countdown = setInterval(tick, 500);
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
  byId('tabs').hidden = name !== 'setup';
  if (name === 'setup') panel();
  else leaderboard.hidden = progress.hidden = true;
  byId(name + '-title').focus({preventScroll:true});
  window.scrollTo(0,0);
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
  game.inert = true;
  try {
    return await callback();
  } catch (failure) {
    notice(failure.message);
    error.scrollIntoView({block:'center'});
  } finally {
    pending = false;
    game.setAttribute('aria-busy', 'false');
    status.textContent = '';
    game.inert = false;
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
  clearInterval(countdown);
  if (next?.state === 'expired') {
    tab = 'arena';
    home();
    notice('Пять минут закончились. Этот раунд закрыт.');
    return;
  }
  data = next;
  if (data) tab = 'arena';
  byId('share').hidden = !data?.can_invite;
  if (data?.id) {
    byId('last-room').href = roomLink('duel', data.id);
    byId('last-room').hidden = false;
    try { localStorage.setItem('adym-last-room', data.id); } catch {}
  }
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
    startClock(data.seconds_left);
    byId('play-title').textContent = data.name ? 'Дуэль · ' + data.name + ' (бот)' : 'Твой вариант';
  }
  if (data.state === 'finished') {
    byId('finished-title').textContent = data.score === data.rival_score
      ? 'Ничья!'
      : data.score > data.rival_score ? 'Ты победил!' : 'В этот раз победил соперник';
    byId('own-score').textContent = `${data.score} из ${data.total}`;
    byId('opponent-label').textContent = data.name || (data.open_match ? 'Соперник' : 'Друг');
    byId('opponent-score').textContent = `${data.rival_score} из ${data.total}`;
    if (data.timed_out) {
      byId('finished-title').textContent = 'У соперника вышло время';
      byId('opponent-score').textContent = 'Время вышло';
    }
    byId('review-list').replaceChildren(...data.review.map(reviewRow));
    byId('bot-review').hidden = !data.bot_mistakes?.length;
    byId('bot-review-list').replaceChildren(...(data.bot_mistakes || []).map(reviewRow));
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
  if (tab === 'arena') void request('duels/path', {}).then(result => {
    quota = result.quota;
    if (tab === 'arena' && !data) renderPath();
  }).catch(failure => notice(failure.message));
}

function enter(next) {
  if (next.id) history.replaceState(null, '', roomLink('duel', next.id));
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
      if (entry.is_you) row.className = 'own';
      row.textContent = `${entry.is_you ? 'Ты' : entry.training ? `${entry.name} · бот` : 'Игрок'} · ${entry.xp} XP`;
      return row;
    }));
  } catch (failure) {
    list.replaceChildren();
    login.hidden = failure.status !== 401;
    label.textContent = login.hidden ? failure.message : 'Войди, чтобы увидеть рейтинг и зарабатывать XP.';
  }
}

function create(mode, topic = byId('topic').value) {
  const level = 'normal';
  return action(async () => {
    const search = byId('searching');
    if (!['quick','match'].includes(mode)) {
      enter(await request('duels/create', {mode, level, topic}));
      return;
    }
    byId('search-topic').textContent = byId('topic').selectedOptions[0].textContent;
    search.hidden = false;
    try {
      await new Promise(resolve => setTimeout(resolve, 1700));
      const room = await request('duels/create', {mode, level, topic});
      enter(room);
    } finally {
      search.hidden = true;
    }
  }, 'Готовим задания…');
}

let inviteId;
for (const button of document.querySelectorAll('[data-subject]')) {
  button.addEventListener('click', () => { if (!quota) return;
    chapter = undefined;
    subject = button.dataset.subject;
    try { localStorage.setItem('adym-subject', subject); } catch {}
    selected = undefined; renderPath(); });
}
byId('create-match').addEventListener('click', () => create('match'));
for (const button of document.querySelectorAll('[data-tab]')) {
  button.onclick = () => { if (quota) switchTab(button.dataset.tab); };
}
byId('topic').onchange = event => { selected = event.target.value; };
byId('create-friend').addEventListener('click', () => create('friend'));
byId('create-bot').addEventListener('click', () => create('quick'));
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
byId('rematch').addEventListener('click', () => create(data.open_match ? 'match' : data.mode === 'bot' ? 'quick' : data.mode, data.topic));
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
byId('last-room').onclick = event => {
  event.preventDefault();
  const id = new URLSearchParams(byId('last-room').hash.slice(1)).get('duel');
  void action(async () => enter(await request('duels/state', {id})));
};
for (const button of document.querySelectorAll('[data-home]')) button.addEventListener('click', home);

progress.addEventListener('toggle', () => { if (progress.open) void loadProgress(); });

try {
  const session = await request('session');
  token = session.token;
  try { if (localStorage.getItem('adym-subject') === 'russian') subject = 'russian'; } catch {}
  await loadPath();
  panel();
  try {
    const last = localStorage.getItem('adym-last-room');
    if (last && /^[A-Za-z0-9_-]{32}$/.test(last)) {
      byId('last-room').href = roomLink('duel', last);
      byId('last-room').hidden = false;
    }
  } catch {}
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
    switchTab('arena');
  }
} catch (failure) {
  notice(failure.message);
} finally {
  game.setAttribute('aria-busy', 'false');
}
