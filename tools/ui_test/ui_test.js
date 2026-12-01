const { JSDOM } = require('jsdom');
const BASE = (process.env.BASE_URL || 'http://localhost:8000').replace(/\/$/, '');
const ADMIN_PW = process.env.ADMIN_PASSWORD || 'admin-pass-123';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const tag = String(Date.now()).slice(-7);
const user = `ui${tag}`, other = `peer${tag}`, pw = 'correct-horse-1';
let pass = 0, fail = 0;

async function api(method, path, token, body) {
  const r = await fetch(BASE + path, { method, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const t = await r.text(); return { status: r.status, data: t ? JSON.parse(t) : null };
}

(async () => {
  const html = await (await fetch(BASE + '/')).text();
  const page = new JSDOM(html, {
    url: BASE + '/', runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true,
    beforeParse(w) {
      w.fetch = (u, o) => fetch(new URL(u, w.location.href), o);
      w.confirm = () => true;
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
    },
  });
  const win = page.window, doc = win.document;
  const $ = (s) => doc.querySelector(s), $$ = (s) => [...doc.querySelectorAll(s)];
  const text = () => doc.body.textContent;
  async function waitFor(fn, desc, timeout = 12000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) { try { const v = fn(); if (v) return v; } catch (e) {} await sleep(100); }
    throw new Error('timed out waiting for: ' + desc);
  }
  async function step(label, fn) {
    try { await fn(); console.log('  [PASS] ' + label); pass++; }
    catch (e) { console.log('  [FAIL] ' + label + ' -> ' + e.message); fail++; }
  }
  const setVal = (sel, v) => { const el = $(sel); el.value = v; el.dispatchEvent(new win.Event('input', { bubbles: true })); };
  const submit = (sel) => $(sel).dispatchEvent(new win.Event('submit', { bubbles: true, cancelable: true }));
  const clickLink = (href) => { const a = $(`a[href="${href}"]`); if (!a) throw new Error('no link ' + href); a.click(); };
  const path = () => win.location.pathname;
  let postId, postTitle = `UI post ${tag}`;

  console.log('\n== Boot and public pages ==');
  await step('home page renders with a Log in link', async () => {
    await waitFor(() => text().includes('Latest posts'), 'home');
    if (!$('a[href="/login"]')) throw new Error('no login link');
  });

  console.log('\n== Register and log in ==');
  await step('register through the form logs the user in', async () => {
    clickLink('/register');
    await waitFor(() => $('#auth-form'), 'register form');
    setVal('#f-username', user); setVal('#f-email', `${user}@example.com`); setVal('#f-password', pw);
    submit('#auth-form');
    await waitFor(() => $('#logout') && $('.who').textContent.includes(user), 'logged in nav');
  });
  await step('registering a duplicate shows an inline error', async () => {
    $('#logout').click(); await waitFor(() => !$('#logout'), 'logged out');
    clickLink('/register'); await waitFor(() => $('#auth-form'), 'form');
    setVal('#f-username', user); setVal('#f-email', `x${user}@example.com`); setVal('#f-password', pw);
    submit('#auth-form');
    await waitFor(() => $('#auth-error').textContent.toLowerCase().includes('taken'), 'error text');
  });
  await step('wrong password shows an error', async () => {
    clickLink('/login'); await waitFor(() => $('#auth-form'), 'login form');
    setVal('#f-username', user); setVal('#f-password', 'nope-nope-nope'); submit('#auth-form');
    await waitFor(() => $('#auth-error').textContent.includes('Wrong'), 'error');
  });

  // promote to poster with the admin API (this is what an admin would do)
  const adm = (await api('POST', '/api/auth/login', null, { username: 'admin', password: ADMIN_PW })).data;
  const users = (await api('GET', '/api/auth/users?page_size=100', adm.access_token)).data.items;
  await api('PATCH', `/api/auth/users/${users.find((u) => u.username === user).id}/role`, adm.access_token, { role: 'poster' });

  await step('login through the form shows the poster role and Write link', async () => {
    setVal('#f-username', user); setVal('#f-password', pw); submit('#auth-form');
    await waitFor(() => $('.who') && $('.who').textContent.includes('(poster)'), 'poster nav');
    if (!$('a[href="/editor"]')) throw new Error('no Write link');
  });

  console.log('\n== Write and publish a post ==');
  await step('editor publishes a post and opens it', async () => {
    clickLink('/editor'); await waitFor(() => $('#post-form'), 'editor');
    setVal('#p-title', postTitle);
    setVal('#p-body', `# Big heading\n\nSome **bold** text and a [link](https://example.com).\n\n- item one\n- item two\n\n\`\`\`\ncode here <b>x</b>\n\`\`\`\n\n<script>window.hacked=1</script> <img src=x onerror="window.hacked=2">\n\nmarker${tag}`);
    setVal('#p-cats', 'ui-test, Demo');
    $('button[data-mode=publish]').click();
    await waitFor(() => /^\/posts\//.test(path()) && $('.post-body h1'), 'post page');
    postId = path().split('/')[2];
  });
  await step('markdown is rendered (heading, bold, list, code, link)', async () => {
    const b = $('.post-body');
    if (!b.querySelector('h1') || !b.querySelector('strong') || b.querySelectorAll('li').length !== 2 || !b.querySelector('pre code') || !b.querySelector('a[href="https://example.com"]')) throw new Error(b.innerHTML);
  });
  await step('HTML in the post body is escaped, not executed', async () => {
    const b = $('.post-body');
    if (b.querySelector('script') || b.querySelector('img') || win.hacked) throw new Error('XSS got through');
    if (!b.textContent.includes('<script>')) throw new Error('script text missing');
  });
  await step('categories were lowercased and shown as chips', async () => {
    const chips = $$('.chips .chip').map((c) => c.textContent);
    if (!chips.includes('ui-test') || !chips.includes('demo')) throw new Error(chips.join(','));
  });

  console.log('\n== Browse and search ==');
  await step('post appears on the home page', async () => {
    $('a.brand').click(); await waitFor(() => text().includes(postTitle), 'post in list');
  });
  await step('keyword search finds it', async () => {
    setVal('#filters input[name=q]', `marker${tag}`); submit('#filters');
    await waitFor(() => win.location.search.includes('q=') && text().includes(postTitle) && $$('article.card').length === 1, 'search result');
  });
  await step('category chip filters the list', async () => {
    $('a.brand').click(); await waitFor(() => text().includes('Latest posts'), 'home');
    const chip = await waitFor(() => $('a.chip[href="/?category=ui-test"]'), 'chip');
    chip.click();
    await waitFor(() => win.location.search.includes('category=ui-test') && text().includes(postTitle), 'category list');
  });

  console.log('\n== Comments and replies ==');
  await step('post a comment: pending then visible', async () => {
    $(`a[href="/posts/${postId}"]`).click();
    await waitFor(() => $('#comment-form-area textarea'), 'comment form');
    $('#comment-form-area textarea').value = 'First comment from the UI';
    $('#comment-form-area [data-do=submit]').click();
    await waitFor(() => $('#comments').textContent.includes('First comment from the UI'), 'comment shown');
    await waitFor(() => $('.comment .status.PENDING') === null && $('#comments').textContent.includes('First comment'), 'no longer pending', 10000);
  });
  await step('reply appears nested under the comment', async () => {
    $('#comments button[data-act=reply]').click();
    const ta = await waitFor(() => $('#comments .reply-form textarea'), 'reply box');
    ta.value = 'A reply from the UI';
    $('#comments .reply-form [data-do=submit]').click();
    await waitFor(() => $('#comments .replies') && $('#comments .replies').textContent.includes('A reply from the UI'), 'reply nested');
  });
  await step('edit own comment', async () => {
    $('#comments > .comment > .actions button[data-act=edit]').click();
    const ta = await waitFor(() => $('#comments .reply-form textarea'), 'edit box');
    ta.value = 'First comment (edited)';
    $('#comments .reply-form [data-do=submit]').click();
    await waitFor(() => $('#comments').textContent.includes('First comment (edited)'), 'edited text');
  });

  console.log('\n== Follow and notifications ==');
  await step('follow a category from the post page', async () => {
    const btn = await waitFor(() => $('#follow button[data-follow=category]'), 'follow button');
    btn.click();
    await waitFor(() => $('#follow button[data-follow=category]').textContent.startsWith('Following'), 'now following');
  });
  await step('author does not get a follow-yourself button', async () => {
    if ($('#follow button[data-follow=author]')) throw new Error('author button shown');
  });
  // another user comments on this post through the API
  await api('POST', '/api/auth/register', null, { username: other, email: `${other}@example.com`, password: pw });
  const peer = (await api('POST', '/api/auth/login', null, { username: other, password: pw })).data.access_token;
  await api('POST', '/api/comments', peer, { post_id: postId, body: 'Hello from a peer' });
  await step('notifications page shows the new-comment notice', async () => {
    await sleep(1500);
    clickLink('/notifications');
    await waitFor(() => text().includes(`${other} commented on your post`), 'inbox entry', 15000);
  });
  await step('subscription is listed and preferences load', async () => {
    if (!text().includes('category') || !text().includes('ui-test')) throw new Error('subscription missing');
    if (!$('#pref-form input[name=email_enabled]').checked) throw new Error('prefs not loaded');
  });
  await step('mark all read clears the unread badge', async () => {
    $('#read-all').click();
    await waitFor(() => !$('.notif.unread') && !$('nav .badge'), 'all read');
  });
  await step('saving preferences works', async () => {
    $('#pref-form input[name=notify_replies]').checked = false;
    submit('#pref-form');
    await waitFor(() => $('#flash').textContent.includes('Preferences saved'), 'saved flash');
    const p = (await api('GET', '/api/notifications/preferences', JSON.parse(win.localStorage.getItem('token') ? JSON.stringify(win.localStorage.getItem('token')) : 'null'))).data;
    if (!p || p.notify_replies !== false) throw new Error(JSON.stringify(p));
  });

  console.log('\n== Access control in the UI ==');
  await step('poster cannot open the admin page', async () => {
    win.history.pushState({}, '', '/admin'); win.dispatchEvent(new win.PopStateEvent('popstate'));
    await waitFor(() => text().includes('Admins only'), 'forbidden message');
  });

  console.log('\n== Admin ==');
  await step('admin logs in and sees the user table', async () => {
    $('#logout').click(); await waitFor(() => !$('#logout'), 'logout');
    clickLink('/login'); await waitFor(() => $('#auth-form'), 'login form');
    setVal('#f-username', 'admin'); setVal('#f-password', ADMIN_PW); submit('#auth-form');
    await waitFor(() => $('.who') && $('.who').textContent.includes('(admin)'), 'admin nav');
    clickLink('/admin');
    await waitFor(() => $('tr[data-uid]') && text().includes(other), 'users table');
  });
  await step('admin can see and delete a post from moderation', async () => {
    const row = await waitFor(() => $(`tr[data-pid="${postId}"]`), 'post row');
    row.querySelector('[data-del-post]').click();
    await waitFor(() => !$(`tr[data-pid="${postId}"]`), 'row removed');
    const r = await api('GET', `/api/posts/${postId}`);
    if (r.status !== 404) throw new Error('post still exists: ' + r.status);
  });
  await step('admin deletes a user from the table', async () => {
    const row = $$('tr[data-uid]').find((r) => r.textContent.includes(other));
    row.querySelector('[data-del-user]').click();
    await waitFor(() => !$$('tr[data-uid]').some((r) => r.textContent.includes(other)), 'user row removed');
  });
  await step('deep link to a deleted post shows a friendly error', async () => {
    win.history.pushState({}, '', `/posts/${postId}`); win.dispatchEvent(new win.PopStateEvent('popstate'));
    await waitFor(() => text().includes('could not be found'), 'not found message');
  });

  console.log(`\n${pass} passed, ${fail} failed`);
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error('harness error', e); process.exit(2); });
