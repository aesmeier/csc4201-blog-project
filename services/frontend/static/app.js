/* Blog single-page app. No build step, no external libraries.
   Talks to the backend through the gateway: /api/auth, /api/posts, /api/categories,
   /api/comments and /api/notifications. */
(function () {
  'use strict';

  // ---------------------------------------------------------------- state & helpers
  function safeParse(s) { try { return JSON.parse(s); } catch (e) { return null; } }

  var state = {
    token: localStorage.getItem('token') || null,
    user: safeParse(localStorage.getItem('user')),
    unread: 0
  };

  var $app = document.getElementById('app');
  var $nav = document.getElementById('nav');
  var $flash = document.getElementById('flash');
  var flashTimer = null;
  var routeSeq = 0; // bumped on every navigation; late replies from older navigations are dropped

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function fmtDate(iso) { return iso ? new Date(iso).toLocaleString() : ''; }
  function isPoster() { return !!state.user && (state.user.role === 'poster' || state.user.role === 'admin'); }
  function isAdmin() { return !!state.user && state.user.role === 'admin'; }

  function flash(msg, kind) {
    $flash.innerHTML = '<div class="flash ' + (kind || '') + '">' + esc(msg) + '</div>';
    clearTimeout(flashTimer);
    flashTimer = setTimeout(function () { $flash.innerHTML = ''; }, 5000);
  }

  function tokenExpired(t) {
    try {
      var p = JSON.parse(atob(t.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')));
      return p.exp * 1000 < Date.now();
    } catch (e) { return true; }
  }

  // ---------------------------------------------------------------- API client
  function api(path, opts) {
    opts = opts || {};
    var headers = { 'Accept': 'application/json' };
    if (opts.body !== undefined) headers['Content-Type'] = 'application/json';
    if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
    var seq = routeSeq, isGet = !opts.method || opts.method === 'GET';
    return fetch(path, {
      method: opts.method || 'GET',
      headers: headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined
    }).then(function (res) {
      if (isGet && seq !== routeSeq) throw { stale: true };
      if (res.status === 204) return null;
      return res.json().catch(function () { return null; }).then(function (data) {
        if (!res.ok) {
          var err = (data && data.error) || {};
          if (res.status === 401 && state.token) logout(true);
          throw { status: res.status, code: err.code, message: err.message || res.statusText, details: err.details };
        }
        return data;
      });
    }, function () {
      throw { status: 0, message: 'Network error. Is the server reachable?' };
    });
  }

  function errText(e) {
    var msg = (e && e.message) || 'Something went wrong';
    if (e && e.details && e.details.length) {
      msg += ': ' + e.details.map(function (d) { return d.field + ' ' + d.issue; }).join('; ');
    }
    return msg;
  }

  function fail(e) {
    if (e && e.stale) return; // reply to a page the user already left
    flash(errText(e), 'error');
  }

  // ---------------------------------------------------------------- session
  function setSession(token, user) {
    state.token = token;
    state.user = user;
    localStorage.setItem('token', token);
    localStorage.setItem('user', JSON.stringify(user));
    renderNav();
    refreshUnread();
  }

  function logout(expired) {
    state.token = null; state.user = null; state.unread = 0;
    localStorage.removeItem('token'); localStorage.removeItem('user');
    renderNav();
    if (expired) { flash('Your session expired. Please log in again.', 'error'); go('/login'); }
  }

  function refreshUnread() {
    if (!state.token) return;
    api('/api/notifications/unread-count').then(function (r) {
      if (r && r.unread !== state.unread) { state.unread = r.unread; renderNav(); }
    }).catch(function () {});
  }

  // ---------------------------------------------------------------- markdown (escapes first)
  function inline(s) {
    return s
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>')
      .replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/)[^\s)]+)\)/g,
        '<a href="$2" rel="noopener noreferrer">$1</a>');
  }

  function md(src) {
    var code = [];
    var text = esc(src).replace(/\r\n?/g, '\n').replace(/```[^\n]*\n([\s\S]*?)```/g, function (m, body) {
      code.push('<pre><code>' + body + '</code></pre>');
      return '\n\u0000' + (code.length - 1) + '\u0000\n';
    });
    var out = [], para = [], list = null;
    function flushPara() {
      if (para.length) { out.push('<p>' + inline(para.join('\n')).replace(/\n/g, '<br>') + '</p>'); para = []; }
    }
    function flushList() {
      if (list) {
        out.push('<' + list.tag + '>' + list.items.map(function (i) { return '<li>' + inline(i) + '</li>'; }).join('') + '</' + list.tag + '>');
        list = null;
      }
    }
    text.split('\n').forEach(function (line) {
      var m;
      if (!line.trim()) { flushPara(); flushList(); return; }
      if ((m = line.match(/^\u0000(\d+)\u0000$/))) { flushPara(); flushList(); out.push(code[+m[1]]); return; }
      if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
        flushPara(); flushList();
        out.push('<h' + m[1].length + '>' + inline(m[2]) + '</h' + m[1].length + '>'); return;
      }
      if ((m = line.match(/^\s*[-*]\s+(.*)$/))) {
        flushPara(); if (!list || list.tag !== 'ul') { flushList(); list = { tag: 'ul', items: [] }; }
        list.items.push(m[1]); return;
      }
      if ((m = line.match(/^\s*\d+\.\s+(.*)$/))) {
        flushPara(); if (!list || list.tag !== 'ol') { flushList(); list = { tag: 'ol', items: [] }; }
        list.items.push(m[1]); return;
      }
      if ((m = line.match(/^&gt;\s?(.*)$/))) { flushPara(); flushList(); out.push('<blockquote>' + inline(m[1]) + '</blockquote>'); return; }
      flushList(); para.push(line);
    });
    flushPara(); flushList();
    return out.join('\n');
  }

  // ---------------------------------------------------------------- routing
  var routes = [
    [/^\/$/, homePage],
    [/^\/posts\/([^/]+)$/, postPage],
    [/^\/login$/, loginPage],
    [/^\/register$/, registerPage],
    [/^\/editor$/, editorPage],
    [/^\/editor\/([^/]+)$/, editorPage],
    [/^\/notifications$/, notificationsPage],
    [/^\/admin$/, adminPage]
  ];

  function go(path) {
    history.pushState({}, '', path);
    route();
  }

  function loading() { $app.innerHTML = '<p class="muted">Loading...</p>'; }

  function showError(e) {
    var msg = e && e.status === 404 ? 'That page or item could not be found.' : errText(e);
    $app.innerHTML = '<div class="card"><h2>' + (e && e.status === 403 ? 'Not allowed' : 'Something went wrong') +
      '</h2><p>' + esc(msg) + '</p><p><a href="/">Back to all posts</a></p></div>';
  }

  function route() {
    var url = new URL(location.href);
    var path = url.pathname.replace(/\/+$/, '') || '/';
    var handler = null, args = [];
    for (var i = 0; i < routes.length; i++) {
      var m = path.match(routes[i][0]);
      if (m) { handler = routes[i][1]; args = m.slice(1).map(decodeURIComponent); break; }
    }
    var seq = ++routeSeq;
    if (!handler) { showError({ status: 404 }); return Promise.resolve(); }
    loading();
    return Promise.resolve().then(function () { return handler(args, url.searchParams); })
      .catch(function (e) { if (!(e && e.stale)) showError(e); })
      .then(function () {
        if (seq !== routeSeq) return;
        if (location.hash) {
          var el = document.getElementById(location.hash.slice(1));
          if (el) el.scrollIntoView();
        } else { window.scrollTo(0, 0); }
        refreshUnread();
      });
  }

  document.addEventListener('click', function (ev) {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey) return;
    var a = ev.target.closest ? ev.target.closest('a[href]') : null;
    if (!a || a.target || a.hasAttribute('download')) return;
    var href = a.getAttribute('href');
    if (!href || href.charAt(0) !== '/' || href.indexOf('/api/') === 0 || href.indexOf('//') === 0) return;
    ev.preventDefault();
    go(href);
  });
  window.addEventListener('popstate', route);

  // ---------------------------------------------------------------- nav
  function renderNav() {
    var u = state.user;
    $nav.innerHTML =
      '<div class="nav-inner">' +
      '<a class="brand" href="/">Blog</a>' +
      '<form id="nav-search" class="search"><input name="q" placeholder="Search posts" aria-label="Search posts"></form>' +
      '<nav>' +
      (isPoster() ? '<a href="/editor">Write</a>' : '') +
      (u ? '<a href="/notifications">Notifications' + (state.unread ? ' <span class="badge">' + state.unread + '</span>' : '') + '</a>' : '') +
      (isAdmin() ? '<a href="/admin">Admin</a>' : '') +
      (u ? '<span class="who">' + esc(u.username) + ' <small>(' + esc(u.role) + ')</small></span><button id="logout" class="link">Log out</button>'
         : '<a href="/login">Log in</a><a href="/register">Register</a>') +
      '</nav></div>';
    $nav.querySelector('#nav-search').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var q = ev.target.elements.q.value.trim();
      go(q ? '/?q=' + encodeURIComponent(q) : '/');
    });
    var lo = $nav.querySelector('#logout');
    if (lo) lo.addEventListener('click', function () { logout(false); go('/'); });
  }

  // ---------------------------------------------------------------- home
  function chips(cats) {
    return (cats || []).map(function (c) {
      return '<a class="chip" href="/?category=' + encodeURIComponent(c) + '">' + esc(c) + '</a>';
    }).join('');
  }

  function homePage(_, q) {
    var query = q.get('q') || '', category = q.get('category') || '';
    var sort = q.get('sort') || 'date_desc', page = parseInt(q.get('page') || '1', 10) || 1;
    if (sort === 'relevance' && !query) sort = 'date_desc';
    var qs = new URLSearchParams();
    if (query) qs.set('q', query);
    if (category) qs.set('category', category);
    qs.set('sort', sort); qs.set('page', page); qs.set('page_size', 10);

    return Promise.all([api('/api/posts?' + qs.toString()), api('/api/categories')]).then(function (r) {
      var posts = r[0], cats = r[1].items;
      var catOptions = '<option value="">All categories</option>' + cats.map(function (c) {
        return '<option value="' + esc(c.name) + '"' + (c.name === category ? ' selected' : '') + '>' + esc(c.name) + ' (' + c.post_count + ')</option>';
      }).join('');
      var html = '<h1>' + (query ? 'Search results' : 'Latest posts') + '</h1>' +
        '<form id="filters" class="filters">' +
        '<input name="q" placeholder="Keywords" value="' + esc(query) + '">' +
        '<select name="category" aria-label="Category">' + catOptions + '</select>' +
        '<select name="sort" aria-label="Sort">' +
        '<option value="date_desc"' + (sort === 'date_desc' ? ' selected' : '') + '>Newest first</option>' +
        '<option value="date_asc"' + (sort === 'date_asc' ? ' selected' : '') + '>Oldest first</option>' +
        '<option value="relevance"' + (sort === 'relevance' ? ' selected' : '') + '>Most relevant</option>' +
        '</select><button type="submit">Apply</button></form>';

      if (!posts.items.length) {
        html += '<div class="card muted">No posts found.</div>';
      }
      posts.items.forEach(function (p) {
        html += '<article class="card"><h2><a href="/posts/' + esc(p.id) + '">' + esc(p.title) + '</a></h2>' +
          '<p class="meta">by <strong>' + esc(p.author.username) + '</strong> &middot; ' + esc(fmtDate(p.published_at)) + '</p>' +
          '<p>' + esc(p.excerpt) + '</p>' +
          (p.categories.length ? '<div class="chips">' + chips(p.categories) + '</div>' : '') + '</article>';
      });

      var pages = Math.max(1, Math.ceil(posts.total / posts.page_size));
      function pageUrl(n) {
        var s = new URLSearchParams(); if (query) s.set('q', query); if (category) s.set('category', category);
        if (sort !== 'date_desc') s.set('sort', sort); if (n > 1) s.set('page', n);
        var str = s.toString(); return '/' + (str ? '?' + str : '');
      }
      if (pages > 1) {
        html += '<div class="pager"><span>' + (page > 1 ? '<a href="' + pageUrl(page - 1) + '">&larr; Newer</a>' : '') + '</span>' +
          '<span class="muted">Page ' + page + ' of ' + pages + '</span>' +
          '<span>' + (page < pages ? '<a href="' + pageUrl(page + 1) + '">Older &rarr;</a>' : '') + '</span></div>';
      }
      $app.innerHTML = html;
      $app.querySelector('#filters').addEventListener('submit', function (ev) {
        ev.preventDefault();
        var f = ev.target.elements, s = new URLSearchParams();
        if (f.q.value.trim()) s.set('q', f.q.value.trim());
        if (f.category.value) s.set('category', f.category.value);
        if (f.sort.value !== 'date_desc') s.set('sort', f.sort.value);
        var str = s.toString(); go('/' + (str ? '?' + str : ''));
      });
    });
  }

  // ---------------------------------------------------------------- post page
  var REJECT_REASONS = {
    COMMENTS_DISABLED: 'comments are turned off for this post',
    POST_NOT_FOUND: 'the post no longer exists',
    POST_NOT_PUBLISHED: 'the post is not published'
  };

  function postPage(args) {
    var id = args[0];
    return api('/api/posts/' + encodeURIComponent(id)).then(function (post) {
      return Promise.all([
        api('/api/posts/' + encodeURIComponent(id) + '/related').catch(function () { return { items: [] }; }),
        state.user ? api('/api/notifications/subscriptions').catch(function () { return { items: [] }; }) : Promise.resolve({ items: [] })
      ]).then(function (r) { renderPost(post, r[0].items, r[1].items); });
    });
  }

  function followButtons(post, subs) {
    if (!state.user) return '';
    function find(type, target) {
      for (var i = 0; i < subs.length; i++) if (subs[i].target_type === type && subs[i].target_id === target) return subs[i];
      return null;
    }
    var html = '', items = [];
    if (state.user.id !== post.author.id) items.push(['author', post.author.id, post.author.username]);
    (post.categories || []).forEach(function (c) { items.push(['category', c, '#' + c]); });
    items.forEach(function (it) {
      var s = find(it[0], it[1]);
      html += '<button class="small ' + (s ? '' : 'secondary') + '" data-follow="' + esc(it[0]) + '" data-target="' + esc(it[1]) +
        '" data-sub="' + (s ? esc(s.id) : '') + '">' + (s ? 'Following ' : 'Follow ') + esc(it[2]) + '</button> ';
    });
    return html ? '<div class="row" id="follow-row"><span class="muted">Get notified:</span> ' + html + '</div>' : '';
  }

  function renderPost(post, related, subs) {
    var canManage = state.user && (state.user.id === post.author.id || isAdmin());
    var html = '<div class="cols two"><div>' +
      '<article class="card"><h1>' + esc(post.title) + '</h1>' +
      '<p class="meta">by <strong>' + esc(post.author.username) + '</strong> &middot; ' +
      esc(fmtDate(post.published_at || post.created_at)) +
      (post.status === 'draft' ? ' &middot; <span class="status draft">draft</span>' : '') + '</p>' +
      (post.categories.length ? '<div class="chips">' + chips(post.categories) + '</div>' : '') +
      '<div class="post-body">' + md(post.body) + '</div>' +
      (canManage ? '<div class="row">' +
        '<a class="btn secondary" href="/editor/' + esc(post.id) + '" style="padding:7px 14px;border:1px solid #2f5bea;border-radius:8px">Edit</a>' +
        (post.status === 'draft' ? '<button id="publish">Publish</button>' : '') +
        '<button id="delete-post" class="danger">Delete</button></div>' : '') +
      '<div id="follow">' + followButtons(post, subs) + '</div></article>' +
      '<section class="card"><h2>Comments</h2><div id="comments"><p class="muted">Loading comments...</p></div>' +
      '<div id="comment-form-area"></div></section></div>' +
      '<aside><div class="card"><h3 style="margin-top:0">Related posts</h3>' +
      (related.length ? '<ul>' + related.map(function (p) {
        return '<li><a href="/posts/' + esc(p.id) + '">' + esc(p.title) + '</a></li>';
      }).join('') + '</ul>' : '<p class="muted">No related posts yet.</p>') + '</div></aside></div>';
    $app.innerHTML = html;

    // post actions
    var del = $app.querySelector('#delete-post');
    if (del) del.addEventListener('click', function () {
      if (!confirm('Delete this post and all of its comments?')) return;
      api('/api/posts/' + post.id, { method: 'DELETE' }).then(function () { flash('Post deleted', 'ok'); go('/'); })
        .catch(function (e) { fail(e); });
    });
    var pub = $app.querySelector('#publish');
    if (pub) pub.addEventListener('click', function () {
      api('/api/posts/' + post.id + '/publish', { method: 'POST' }).then(function () { flash('Published', 'ok'); route(); })
        .catch(function (e) { fail(e); });
    });
    var follow = $app.querySelector('#follow');
    follow.addEventListener('click', function (ev) {
      var b = ev.target.closest('button[data-follow]');
      if (!b) return;
      var req = b.getAttribute('data-sub')
        ? api('/api/notifications/subscriptions/' + b.getAttribute('data-sub'), { method: 'DELETE' })
        : api('/api/notifications/subscriptions', { method: 'POST', body: { target_type: b.getAttribute('data-follow'), target_id: b.getAttribute('data-target') } });
      req.then(function () { return api('/api/notifications/subscriptions'); }).then(function (r) {
        follow.innerHTML = followButtons(post, r.items);
      }).catch(function (e) { fail(e); });
    });

    loadComments(post);
    renderCommentForm(post);
  }

  function loadComments(post) {
    return api('/api/comments?post_id=' + post.id + '&page_size=100').then(function (r) {
      var box = $app.querySelector('#comments');
      if (!box) return;
      box.innerHTML = r.items.length ? r.items.map(function (c) { return commentHtml(c, post, false); }).join('')
        : '<p class="muted">No comments yet.</p>';
      if (location.hash) { var el = document.getElementById(location.hash.slice(1)); if (el) el.scrollIntoView(); }
    }).catch(function (e) {
      if (e && e.stale) return;
      var box = $app.querySelector('#comments');
      if (box) box.innerHTML = '<p class="error">' + esc(errText(e)) + '</p>';
    });
  }

  function commentHtml(c, post, isReply) {
    var mine = state.user && state.user.id === c.author.id;
    var deleted = c.status === 'DELETED';
    var html = '<div class="comment" id="comment-' + esc(c.id) + '" data-id="' + esc(c.id) + '">' +
      '<div class="meta"><strong>' + esc(c.author.username) + '</strong> &middot; ' + esc(fmtDate(c.created_at)) +
      (c.status === 'PENDING' ? ' <span class="status PENDING">pending</span>' : '') + '</div>' +
      '<div class="body">' + (deleted ? '<em class="muted">[deleted]</em>' : esc(c.body)) + '</div>';
    if (!deleted) {
      html += '<div class="actions">';
      if (state.user && !isReply && c.status === 'VISIBLE' && post.comments_enabled) html += '<button class="link" data-act="reply">Reply</button>';
      if (mine && c.status === 'VISIBLE') html += '<button class="link" data-act="edit">Edit</button>';
      if (mine || isAdmin()) html += '<button class="link" data-act="delete" style="color:#c0392b">Delete</button>';
      html += '</div>';
    }
    html += '<div class="reply-form"></div>';
    if (c.replies && c.replies.length) {
      html += '<div class="replies">' + c.replies.map(function (r) { return commentHtml(r, post, true); }).join('') + '</div>';
    }
    return html + '</div>';
  }

  function formBox(initial, submitLabel) {
    return '<textarea maxlength="2000" rows="3">' + esc(initial || '') + '</textarea>' +
      '<div class="row" style="margin-top:6px"><button data-do="submit">' + esc(submitLabel) + '</button>' +
      '<button class="secondary" data-do="cancel">Cancel</button></div>';
  }

  function watchComment(post, id) {
    var tries = 0;
    (function poll() {
      tries++;
      api('/api/comments/' + id).then(function (c) {
        if (c.status === 'PENDING' && tries < 20) { setTimeout(poll, 1000); return; }
        if (c.status === 'REJECTED') flash('Comment rejected: ' + (REJECT_REASONS[c.reason] || 'not allowed'), 'error');
        else if (c.status === 'VISIBLE') flash('Comment posted', 'ok');
        loadComments(post);
      }).catch(function () {});
    })();
  }

  function submitComment(post, body, parentId, done) {
    api('/api/comments', { method: 'POST', body: { post_id: post.id, parent_id: parentId || null, body: body } })
      .then(function (c) { done(); loadComments(post); watchComment(post, c.id); })
      .catch(function (e) { fail(e); });
  }

  function renderCommentForm(post) {
    var area = $app.querySelector('#comment-form-area');
    if (!state.user) { area.innerHTML = '<p class="muted"><a href="/login">Log in</a> to comment.</p>'; }
    else if (!post.comments_enabled) { area.innerHTML = '<p class="muted">Comments are turned off for this post.</p>'; }
    else if (post.status !== 'published') { area.innerHTML = '<p class="muted">Comments open once the post is published.</p>'; }
    else {
      area.innerHTML = '<h3>Add a comment</h3>' + formBox('', 'Post comment');
      var ta = area.querySelector('textarea');
      area.querySelector('[data-do=cancel]').style.display = 'none';
      area.querySelector('[data-do=submit]').addEventListener('click', function () {
        var body = ta.value.trim();
        if (!body) return;
        submitComment(post, body, null, function () { ta.value = ''; });
      });
    }

    // actions on individual comments (event delegation)
    var box = $app.querySelector('#comments');
    box.addEventListener('click', function (ev) {
      var btn = ev.target.closest('button[data-act]');
      if (!btn) return;
      var el = btn.closest('.comment'), id = el.getAttribute('data-id'), act = btn.getAttribute('data-act');
      var formArea = el.querySelector('.reply-form');
      if (act === 'delete') {
        if (!confirm('Delete this comment?')) return;
        api('/api/comments/' + id, { method: 'DELETE' }).then(function () { loadComments(post); })
          .catch(function (e) { fail(e); });
      } else if (act === 'reply') {
        formArea.innerHTML = formBox('', 'Reply');
        wireInline(formArea, function (text, close) { submitComment(post, text, id, close); });
      } else if (act === 'edit') {
        var current = el.querySelector('.body').textContent;
        formArea.innerHTML = formBox(current, 'Save');
        wireInline(formArea, function (text, close) {
          api('/api/comments/' + id, { method: 'PUT', body: { body: text } })
            .then(function () { close(); loadComments(post); })
            .catch(function (e) { fail(e); });
        });
      }
    });
  }

  function wireInline(area, onSubmit) {
    var ta = area.querySelector('textarea');
    ta.focus();
    area.querySelector('[data-do=cancel]').addEventListener('click', function () { area.innerHTML = ''; });
    area.querySelector('[data-do=submit]').addEventListener('click', function () {
      var text = ta.value.trim();
      if (text) onSubmit(text, function () { area.innerHTML = ''; });
    });
  }

  // ---------------------------------------------------------------- login / register
  function authForm(title, fields, submitLabel, footer, onSubmit) {
    $app.innerHTML = '<div class="card form"><h1>' + title + '</h1><form id="auth-form" novalidate>' +
      fields.map(function (f) {
        return '<label for="f-' + f[0] + '">' + f[1] + '</label><input id="f-' + f[0] + '" name="' + f[0] + '" type="' + f[2] + '" autocomplete="' + f[3] + '">';
      }).join('') +
      '<p class="error" id="auth-error"></p><button type="submit">' + submitLabel + '</button></form>' +
      '<p class="muted">' + footer + '</p></div>';
    $app.querySelector('#auth-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var vals = {}; fields.forEach(function (f) { vals[f[0]] = ev.target.elements[f[0]].value; });
      var errBox = $app.querySelector('#auth-error'); errBox.textContent = '';
      onSubmit(vals).catch(function (e) { errBox.textContent = errText(e); });
    });
  }

  function doLogin(username, password) {
    return api('/api/auth/login', { method: 'POST', body: { username: username, password: password } }).then(function (r) {
      setSession(r.access_token, r.user);
      flash('Welcome, ' + r.user.username, 'ok');
      go('/');
    });
  }

  function loginPage() {
    authForm('Log in', [['username', 'Username', 'text', 'username'], ['password', 'Password', 'password', 'current-password']],
      'Log in', 'No account? <a href="/register">Register</a>',
      function (v) { return doLogin(v.username.trim(), v.password); });
  }

  function registerPage() {
    authForm('Create an account',
      [['username', 'Username (3-32 letters, digits, underscore)', 'text', 'username'], ['email', 'Email', 'email', 'email'],
       ['password', 'Password (at least 8 characters)', 'password', 'new-password']],
      'Register', 'Already registered? <a href="/login">Log in</a>',
      function (v) {
        return api('/api/auth/register', { method: 'POST', body: { username: v.username.trim(), email: v.email.trim(), password: v.password } })
          .then(function () { return doLogin(v.username.trim(), v.password); });
      });
  }

  // ---------------------------------------------------------------- editor
  function editorPage(args) {
    if (!state.user) { go('/login'); return; }
    if (!isPoster()) {
      $app.innerHTML = '<div class="card"><h2>Posting is restricted</h2><p>Your account can comment but not write posts. Ask an admin to make you a poster.</p></div>';
      return;
    }
    var id = args[0];
    var load = id ? api('/api/posts/' + encodeURIComponent(id)) : Promise.resolve(null);
    var mine = id ? Promise.resolve(null) : api('/api/posts/mine?page_size=50').catch(function () { return null; });
    return Promise.all([load, mine]).then(function (r) {
      var post = r[0], myPosts = r[1];
      if (post && !(post.author.id === state.user.id || isAdmin())) {
        throw { status: 403, message: 'Only the author or an admin can edit this post.' };
      }
      var html = '<h1>' + (post ? 'Edit post' : 'New post') + '</h1><div class="card"><form id="post-form" novalidate>' +
        '<label for="p-title">Title</label><input id="p-title" name="title" maxlength="200" style="width:100%" value="' + esc(post ? post.title : '') + '">' +
        '<label for="p-body">Body (Markdown)</label><textarea id="p-body" name="body" rows="12">' + esc(post ? post.body : '') + '</textarea>' +
        '<label for="p-cats">Categories (comma separated, up to 10)</label><input id="p-cats" name="categories" style="width:100%" value="' + esc(post ? post.categories.join(', ') : '') + '">' +
        '<label class="inline"><input type="checkbox" name="comments_enabled"' + (!post || post.comments_enabled ? ' checked' : '') + '> Allow comments</label>' +
        '<p class="error" id="editor-error"></p><div class="row">' +
        (post ? '<button type="submit" data-mode="save">Save changes</button>' + (post.status === 'draft' ? '<button type="submit" class="secondary" data-mode="publish">Save &amp; publish</button>' : '')
              : '<button type="submit" class="secondary" data-mode="draft">Save draft</button><button type="submit" data-mode="publish">Publish</button>') +
        '</div></form></div>' +
        '<h3>Preview</h3><div class="card post-body" id="preview"></div>';
      if (myPosts) {
        html += '<h3>Your posts</h3><div class="card">' + (myPosts.items.length ? '<table><tr><th>Title</th><th>Status</th><th></th></tr>' +
          myPosts.items.map(function (p) {
            return '<tr><td><a href="/posts/' + esc(p.id) + '">' + esc(p.title) + '</a></td><td><span class="status ' + esc(p.status) + '">' + esc(p.status) + '</span></td>' +
              '<td><a href="/editor/' + esc(p.id) + '">Edit</a></td></tr>';
          }).join('') + '</table>' : '<p class="muted">You have not written anything yet.</p>') + '</div>';
      }
      $app.innerHTML = html;

      var form = $app.querySelector('#post-form'), preview = $app.querySelector('#preview');
      function updatePreview() { preview.innerHTML = md(form.elements.body.value) || '<p class="muted">Nothing to preview.</p>'; }
      form.elements.body.addEventListener('input', updatePreview); updatePreview();

      var mode = null;
      form.addEventListener('click', function (ev) { var b = ev.target.closest('button[data-mode]'); if (b) mode = b.getAttribute('data-mode'); });
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        var f = form.elements, errBox = $app.querySelector('#editor-error'); errBox.textContent = '';
        var cats = f.categories.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean);
        var payload = { title: f.title.value.trim(), body: f.body.value, categories: cats, comments_enabled: f.comments_enabled.checked };
        var action;
        if (!post) {
          payload.status = mode === 'publish' ? 'published' : 'draft';
          action = api('/api/posts', { method: 'POST', body: payload });
        } else {
          action = api('/api/posts/' + post.id, { method: 'PUT', body: payload }).then(function (p) {
            return mode === 'publish' ? api('/api/posts/' + post.id + '/publish', { method: 'POST' }) : p;
          });
        }
        action.then(function (p) {
          flash(p.status === 'published' ? 'Published' : 'Saved', 'ok');
          go(p.status === 'published' ? '/posts/' + p.id : '/editor/' + p.id);
        }).catch(function (e) { errBox.textContent = errText(e); });
      });
    });
  }

  // ---------------------------------------------------------------- notifications
  function notificationsPage(_, q) {
    if (!state.user) { go('/login'); return; }
    var page = parseInt(q.get('page') || '1', 10) || 1;
    return Promise.all([
      api('/api/notifications?page=' + page + '&page_size=15'),
      api('/api/notifications/subscriptions'),
      api('/api/notifications/preferences')
    ]).then(function (r) {
      var inbox = r[0], subs = r[1].items, prefs = r[2];
      return Promise.all(subs.map(function (s) {
        if (s.target_type !== 'author') { s.label = '#' + s.target_id; return null; }
        return api('/api/auth/users/' + encodeURIComponent(s.target_id))
          .then(function (u) { s.label = u.username; })
          .catch(function () { s.label = 'author ' + s.target_id.slice(0, 8); });
      })).then(function () { renderNotifications(inbox, subs, prefs, page); });
    });
  }

  function renderNotifications(inbox, subs, prefs, page) {
    var pages = Math.max(1, Math.ceil(inbox.total / inbox.page_size));
    var html = '<h1>Notifications</h1><div class="cols two"><div>' +
      '<section class="card"><div class="row" style="justify-content:space-between"><h2 style="margin:0">Inbox</h2>' +
      '<button class="secondary small" id="read-all">Mark all read</button></div>' +
      (inbox.items.length ? inbox.items.map(function (n) {
        return '<div class="notif ' + (n.read ? '' : 'unread') + '"><div><a href="' + esc(n.link) + '" data-nid="' + esc(n.id) + '">' + esc(n.message) + '</a>' +
          '<div class="meta">' + esc(fmtDate(n.created_at)) + '</div></div>' + (n.read ? '' : '<span class="badge">new</span>') + '</div>';
      }).join('') : '<p class="muted">Nothing here yet. Follow an author or category on a post to hear about new posts.</p>') +
      (pages > 1 ? '<div class="pager"><span>' + (page > 1 ? '<a href="/notifications?page=' + (page - 1) + '">&larr; Newer</a>' : '') + '</span><span>' +
        (page < pages ? '<a href="/notifications?page=' + (page + 1) + '">Older &rarr;</a>' : '') + '</span></div>' : '') +
      '</section></div><div>' +
      '<section class="card"><h3 style="margin-top:0">Subscriptions</h3>' +
      (subs.length ? '<ul style="padding-left:18px">' + subs.map(function (s) {
        return '<li>' + esc(s.target_type) + ': <strong>' + esc(s.label) + '</strong> <button class="link" data-unsub="' + esc(s.id) + '">remove</button></li>';
      }).join('') + '</ul>' : '<p class="muted">No subscriptions.</p>') +
      '<form id="sub-form" class="row"><input name="category" placeholder="Follow a category" style="flex:1;min-width:0"><button class="small" type="submit">Follow</button></form>' +
      '<p class="muted" style="font-size:.85rem">To follow an author, use the follow button on one of their posts.</p></section>' +
      '<section class="card"><h3 style="margin-top:0">Preferences</h3><form id="pref-form">' +
      '<label class="inline"><input type="checkbox" name="email_enabled"' + (prefs.email_enabled ? ' checked' : '') + '> Send me emails</label><br>' +
      '<label class="inline"><input type="checkbox" name="notify_new_comments"' + (prefs.notify_new_comments ? ' checked' : '') + '> Comments on my posts</label><br>' +
      '<label class="inline"><input type="checkbox" name="notify_replies"' + (prefs.notify_replies ? ' checked' : '') + '> Replies to my comments</label>' +
      '<p><button class="small" type="submit">Save preferences</button></p></form></section></div></div>';
    $app.innerHTML = '<div id="page">' + html + '</div>';
    var pageEl = $app.querySelector('#page');

    $app.querySelector('#read-all').addEventListener('click', function () {
      api('/api/notifications/read-all', { method: 'POST' }).then(function () { state.unread = 0; renderNav(); route(); })
        .catch(function (e) { fail(e); });
    });
    pageEl.addEventListener('click', function (ev) {
      var a = ev.target.closest('a[data-nid]');
      if (a) api('/api/notifications/' + a.getAttribute('data-nid') + '/read', { method: 'POST' }).catch(function () {});
      var u = ev.target.closest('button[data-unsub]');
      if (u) api('/api/notifications/subscriptions/' + u.getAttribute('data-unsub'), { method: 'DELETE' })
        .then(function () { route(); }).catch(function (e) { fail(e); });
    });
    $app.querySelector('#sub-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var v = ev.target.elements.category.value.trim();
      if (!v) return;
      api('/api/notifications/subscriptions', { method: 'POST', body: { target_type: 'category', target_id: v } })
        .then(function () { route(); }).catch(function (e) { fail(e); });
    });
    $app.querySelector('#pref-form').addEventListener('submit', function (ev) {
      ev.preventDefault();
      var f = ev.target.elements;
      api('/api/notifications/preferences', { method: 'PUT', body: {
        email_enabled: f.email_enabled.checked, notify_new_comments: f.notify_new_comments.checked, notify_replies: f.notify_replies.checked
      } }).then(function () { flash('Preferences saved', 'ok'); }).catch(function (e) { fail(e); });
    });
  }

  // ---------------------------------------------------------------- admin
  function adminPage(_, q) {
    if (!state.user) { go('/login'); return; }
    if (!isAdmin()) { throw { status: 403, message: 'Admins only.' }; }
    var page = parseInt(q.get('page') || '1', 10) || 1;
    return Promise.all([api('/api/auth/users?page=' + page + '&page_size=20'), api('/api/posts?page_size=15')]).then(function (r) {
      var users = r[0], posts = r[1];
      var pages = Math.max(1, Math.ceil(users.total / users.page_size));
      var html = '<h1>Administration</h1><section class="card"><h2>Users (' + users.total + ')</h2><table><tr><th>Username</th><th>Email</th><th>Role</th><th>Joined</th><th></th></tr>' +
        users.items.map(function (u) {
          var self = u.id === state.user.id;
          return '<tr data-uid="' + esc(u.id) + '"><td>' + esc(u.username) + (self ? ' <small class="muted">(you)</small>' : '') + '</td><td>' + esc(u.email) + '</td><td>' +
            '<select data-role ' + (self ? 'disabled' : '') + '>' + ['commenter', 'poster', 'admin'].map(function (role) {
              return '<option' + (role === u.role ? ' selected' : '') + '>' + role + '</option>';
            }).join('') + '</select></td><td>' + esc(fmtDate(u.created_at)) + '</td><td>' +
            (self ? '' : '<button class="danger small" data-del-user>Delete</button>') + '</td></tr>';
        }).join('') + '</table>' +
        (pages > 1 ? '<div class="pager"><span>' + (page > 1 ? '<a href="/admin?page=' + (page - 1) + '">&larr; Previous</a>' : '') + '</span><span>' +
          (page < pages ? '<a href="/admin?page=' + (page + 1) + '">Next &rarr;</a>' : '') + '</span></div>' : '') +
        '<p class="muted" style="font-size:.85rem">A role change applies to new logins. Existing sessions keep the old role until they expire (up to 1 hour).</p></section>' +
        '<section class="card"><h2>Moderate posts</h2>' + (posts.items.length ? '<table><tr><th>Title</th><th>Author</th><th></th></tr>' +
        posts.items.map(function (p) {
          return '<tr data-pid="' + esc(p.id) + '"><td><a href="/posts/' + esc(p.id) + '">' + esc(p.title) + '</a></td><td>' + esc(p.author.username) + '</td>' +
            '<td><button class="danger small" data-del-post>Delete</button></td></tr>';
        }).join('') + '</table>' : '<p class="muted">No published posts.</p>') +
        '<p class="muted" style="font-size:.85rem">To remove a single comment, open the post and use Delete next to it.</p></section>';
      $app.innerHTML = '<div id="page">' + html + '</div>';
      var pageEl = $app.querySelector('#page');

      pageEl.addEventListener('change', function (ev) {
        var sel = ev.target.closest('select[data-role]');
        if (!sel) return;
        var uid = sel.closest('tr').getAttribute('data-uid');
        api('/api/auth/users/' + uid + '/role', { method: 'PATCH', body: { role: sel.value } })
          .then(function () { flash('Role updated', 'ok'); }).catch(function (e) { fail(e); route(); });
      });
      pageEl.addEventListener('click', function (ev) {
        var du = ev.target.closest('button[data-del-user]'), dp = ev.target.closest('button[data-del-post]');
        if (du && confirm('Delete this user account?')) {
          api('/api/auth/users/' + du.closest('tr').getAttribute('data-uid'), { method: 'DELETE' })
            .then(function () { flash('User deleted', 'ok'); route(); }).catch(function (e) { fail(e); });
        }
        if (dp && confirm('Delete this post and its comments?')) {
          api('/api/posts/' + dp.closest('tr').getAttribute('data-pid'), { method: 'DELETE' })
            .then(function () { flash('Post deleted', 'ok'); route(); }).catch(function (e) { fail(e); });
        }
      });
    });
  }

  // ---------------------------------------------------------------- start
  if (state.token && tokenExpired(state.token)) {
    state.token = null; state.user = null;
    localStorage.removeItem('token'); localStorage.removeItem('user');
  }
  renderNav();
  setInterval(refreshUnread, 30000);
  route();
})();
