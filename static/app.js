const $ = (s, el = document) => el.querySelector(s);
const make = (tag, text, cls) => { const e = document.createElement(tag); if (text) e.textContent = text; if (cls) e.className = cls; return e; };

document.addEventListener('click', e => {
  const t = e.target.closest('button');
  if (e.target.tagName === 'DIALOG') {            // click outside the box closes it
    const b = e.target.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) e.target.id === 'book-card' ? putBack() : e.target.close();
  }
  if (!t) return;
  if (t.dataset.open) document.getElementById(t.dataset.open).showModal();
  if ('close' in t.dataset) t.closest('dialog').close();
  if ('dismiss' in t.dataset) t.parentElement.remove();
  if (t.dataset.return) takeBack(t.dataset);
  if (t.dataset.renew) renew(t.dataset);
  if (t.dataset.book) bookCard(t.dataset, t);
  if ('putback' in t.dataset) putBack();
});

function takeBack(d) {
  const box = $('#take-back'), form = $('form', box);
  form.action = d.return; form.back.value = d.back; form.back_id.value = d.backid;
  $('h2', box).textContent = 'Take back ' + d.title + '?';
  $('.who', box).textContent = 'From ' + d.member;
  const late = Number(d.late), fine = $('.fine', box);
  fine.textContent = late ? 'Collect a fine of Rs ' + d.fine + '. The book is ' + late + ' days late.' : 'It is on time, so there is no fine.';
  fine.classList.toggle('red', late > 0);
  box.showModal();
}

function renew(d) {
  const box = $('#renew'), form = $('form', box);
  form.action = d.renew; form.back.value = d.back; form.back_id.value = d.backid;
  $('.who', box).textContent = d.member;
  box.showModal();
}

// A form is sent once, even after a double click. If the library refuses it, the typed words come back.
const memory = {
  get: k => { try { return sessionStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { if (v === null) sessionStorage.removeItem(k); else sessionStorage.setItem(k, v); } catch { /* storage is off */ } },
};
document.addEventListener('submit', e => {
  const form = e.target;
  if (form.method !== 'post') return;
  if (form.dataset.sent) { e.preventDefault(); return; }
  form.dataset.sent = '1';
  const box = form.closest('dialog');
  if (box && /^new-/.test(box.id)) memory.set('typed', JSON.stringify([box.id, [...new FormData(form)].filter(([k]) => k !== 'token')]));
});
addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
{
  const typed = memory.get('typed'), refused = $('.flash.bad');
  memory.set('typed', null);
  if (typed && refused) {
    const [id, values] = JSON.parse(typed), box = document.getElementById(id);
    if (box) {
      values.forEach(([k, v]) => { const f = box.querySelector(`[name="${k}"]`); if (f) f.value = v; });
      box.prepend(refused);
      box.showModal();
    }
  }
}

// Quick filter for a list that is already on the page.
document.querySelectorAll('[data-filter]').forEach(input => {
  const list = document.getElementById(input.dataset.filter);
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase();
    list.querySelectorAll('tr:has(td)').forEach(r => { r.hidden = !r.textContent.toLowerCase().includes(q); });
  });
});

const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
const wait = ms => new Promise(done => setTimeout(done, calm ? 0 : ms));

// A book leaves the shelf closed, then its cover opens.
async function bookCard(d, spine) {
  const box = $('#book-card'), dl = $('dl', box), give = $('a.btn', box), list = $('.held', box), reading = d.next !== undefined;
  box.style.setProperty('--shade', getComputedStyle(spine).getPropertyValue('--shade'));
  $('h2', box).textContent = $('.front strong', box).textContent = d.title;
  $('.who', box).textContent = $('.front span', box).textContent = d.author;
  dl.replaceChildren();
  [['On the shelf', d.free + ' of ' + d.total], ['Section', d.section], ['Edition', d.edition], ['Pages', d.pages], ['Language', d.lang], ['ISBN', d.isbn]]
    .forEach(([k, v]) => { const r = make('div'); r.append(make('dt', k), make('dd', v)); dl.append(r); });
  const holders = reading ? [] : JSON.parse(d.holders);
  list.replaceChildren();
  if (reading) {
    const free = d.free !== '0';
    const lines = free ? ['It is on the shelf now.', 'Find it in the ' + d.section + ' section, then take it to the librarian.']
      : ['Every copy is with a reader.', d.next ? 'The next copy is due back on ' + d.next + '.' : 'Ask the librarian when a copy will be back.'];
    lines.forEach(t => list.append(make('li', t)));
    $('.held-small', box).textContent = lines.join(' ');
  }
  holders.forEach(h => {
    const li = make('li'), a = make('a', h.name); a.href = '/members/' + h.id;
    li.append(a, make('small', h.late ? h.late + ' days late' : 'Due back ' + h.due, h.late ? 'red' : ''));
    list.append(li);
  });
  if (!reading && !holders.length) list.append(make('li', 'Nobody. Every copy is on the shelf.', 'empty'));
  if (!reading) $('.held-small', box).textContent = holders.length ? 'With ' + holders.map(h => h.name).join(', ') : '';
  if (give) {
    $('[data-edit]', box).href = '/books/' + d.book + '/edit';
    give.href = '/issue?book=' + d.book;
    give.hidden = d.free === '0';
    $('form', box).action = '/books/' + d.book + '/copy';
  }
  box.classList.remove('open');
  box.showModal();
  await wait(420);
  box.classList.add('open');
}

async function putBack() {
  const box = $('#book-card');
  box.classList.remove('open');
  await wait(560);
  box.close();
}

document.querySelectorAll('dialog[data-start]:not([open])').forEach(d => d.showModal());

// Search while typing: waits for a short pause, and ignores answers that come late.
function lookUp(input, kind, show) {
  let timer, turn = 0;
  const ask = async () => {
    const mine = ++turn, q = input.value.trim();
    if (!q && kind === 'all') return show(null);
    try {
      const r = await fetch('/find?' + new URLSearchParams({ q, kind }));
      if (mine === turn) show(await r.json());
    } catch { if (mine === turn) show({ books: [], members: [], failed: true }); }
  };
  input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(ask, 180); });
  input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); ask(); } });
  if (kind !== 'all') ask();
}
const link = (text, href, cls) => { const a = make('a', text, cls); a.href = href; return a; };

const find = $('#find');
if (find) lookUp(find, 'all', data => {
  const out = $('#found');
  out.replaceChildren();
  if (!data) return;
  if (!data.books.length && !data.members.length) out.append(make('li', data.failed ? 'The library did not answer. Check that the app window is still open.' : 'Nothing matches. Try a shorter word.', 'empty'));
  data.books.forEach(b => {
    const li = make('li', '', 'tone' + b.tone), text = make('div');
    text.append(link(b.name, b.url || '/find-on-shelf/' + b.id), make('small', b.more + ', ' + (b.free ? b.free + ' on the shelf' : 'no copy on the shelf')));
    li.append(make('i', '', 'cloth'), text, link('See on shelf', b.url || '/find-on-shelf/' + b.id, 'btn small plain'));
    if (!b.url && b.free) li.append(link('Give', '/issue?book=' + b.id, 'btn small'));
    out.append(li);
  });
  data.members.forEach(m => {
    const li = make('li'), text = make('div');
    text.append(link(m.name, '/members/' + m.id), make('small', m.type + ' member, holding ' + m.held));
    li.append(text, link('Open card', '/members/' + m.id, 'btn small plain'));
    if (!m.why_not) li.append(link('Give a book', '/issue?member=' + m.id, 'btn small'));
    out.append(li);
  });
});

const give = $('#give');
if (give) {
  const chosen = {}, line = $('#summary'), go = $('.bar .btn', give);
  const update = () => {
    const { member: m, book: b } = chosen;
    go.disabled = !(m && b);
    line.textContent = m && b ? b + ' goes to ' + m + '. Due back ' + line.dataset.due + '.'
      : m ? 'Now choose a book for ' + m + '.' : b ? 'Now choose who is taking ' + b + '.' : 'Choose a member and a book.';
  };
  give.querySelectorAll('[data-pick]').forEach(box => {
    const kind = box.dataset.pick, list = $('ul', box);
    let picked = box.dataset.id ? { id: Number(box.dataset.id), name: box.dataset.name } : null;
    chosen[kind] = picked && picked.name;
    const row = (x, off, note) => {
      const li = make('li'), label = make('label', '', x.tone === undefined ? '' : 'tone' + x.tone), radio = make('input'), text = make('span');
      Object.assign(radio, { type: 'radio', name: kind + '_id', value: x.id, required: true, disabled: Boolean(off), checked: Boolean(picked && picked.id === x.id) });
      radio.addEventListener('change', () => { picked = x; chosen[kind] = x.name; update(); });
      text.append(make('strong', x.name), make('small', note));
      label.append(radio); if (x.tone !== undefined) label.append(make('i', '', 'cloth')); label.append(text);
      li.append(label); return li;
    };
    lookUp($('input[type=search]', box), kind, data => {
      const found = kind === 'member' ? data.members : data.books;
      list.replaceChildren();
      if (picked && !found.some(x => x.id === picked.id)) list.append(row(picked, false, 'Chosen'));
      found.forEach(x => list.append(kind === 'member'
        ? row(x, x.why_not, x.why_not || x.type + ', holding ' + x.held + ' of ' + line.dataset.max)
        : row(x, !x.free, x.more + ', ' + (x.free ? x.free + ' on the shelf' : 'no copy on the shelf'))));
      if (!found.length) list.append(make('li', data.failed ? 'The library did not answer.' : 'Nothing matches. Try a shorter word.', 'empty pad'));
    });
  });
  give.addEventListener('submit', () => { go.disabled = true; });
  update();
}

// The ladder rolls to the bookcase under the pointer or keyboard focus.
document.querySelectorAll('.aisle').forEach(aisle => {
  const ladder = $('.ladder', aisle), stands = [...aisle.querySelectorAll('.stand')];
  const roll = s => { const c = $('.case', s); ladder.style.setProperty('--x', (s.offsetLeft + c.offsetLeft + c.offsetWidth - ladder.clientWidth * .3) + 'px'); };
  const first = () => stands.length && roll(stands[Math.max(stands.length - 2, 0)]);
  ladder.classList.add('still'); first(); addEventListener('load', () => { first(); requestAnimationFrame(() => ladder.classList.remove('still')); }); addEventListener('resize', first);
  stands.forEach(s => {
    s.addEventListener('pointerenter', () => roll(s));
    s.addEventListener('focus', () => roll(s));
    s.addEventListener('click', () => { $('.case', s).style.viewTransitionName = 'bookcase'; });
  });
});

const here = $('.spine.here');
if (here) { here.scrollIntoView({ block: 'center' }); here.focus({ preventScroll: true }); }
document.addEventListener('keydown', e => {
  if (!$('.rack') || $('dialog[open]') || e.altKey || e.ctrlKey || e.metaKey || /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
  const to = e.key === 'ArrowRight' ? $('.pages [rel=next]') : e.key === 'ArrowLeft' ? $('.pages [rel=prev]') : null;
  if (to) to.click();
});
