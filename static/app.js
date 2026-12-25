/* NovelBuddy front-end — vanilla JS, no build step. */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const store = {
    get(key, fallback) {
      try {
        const raw = localStorage.getItem(key);
        return raw === null ? fallback : JSON.parse(raw);
      } catch { return fallback; }
    },
    set(key, value) {
      try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* ignore */ }
    },
    del(key) { try { localStorage.removeItem(key); } catch { /* ignore */ } },
  };

  const state = {
    health: null,
    drafts: [],
    kbs: [],
    current: null,
    beats: [],
    beatsAll: false,
    mode: store.get('nb.mode', 'fast'),
    fontSize: store.get('nb.fontSize', 17),
    theme: store.get('nb.theme', 'light'),
    messages: { fast: [], deep: [] },
    streaming: false,
    saveTimer: null,
    saving: false,
    savingPromise: null,
    jobTimer: null,
    selection: '',
    sessions: {},
    session: '',
    sessionList: [],
    acceptingAll: false,
    chapterCache: [],
    contextChapters: [],
    kbNovelIds: store.get('nb.kbNovelIds', []),
    reviewEditId: null,
    mentions: [],
    mentionBeats: [],
    mentionIdx: 0,
    files: null,
    currentFile: null,
    watchingJobId: null,
  };

  function newSessionId() {
    return crypto.randomUUID
      ? crypto.randomUUID()
      : 's_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8);
  }

  function sessionStoreKey(novelId) {
    return `nb.sessions.${novelId}`;
  }

  function ensureSessionsForNovel(novelId) {
    const stored = store.get(sessionStoreKey(novelId), null);
    const legacy = store.get('nb.session', '');
    const sessions = { fast: '', deep: '' };
    if (stored && typeof stored === 'object') {
      sessions.fast = String(stored.fast || '');
      sessions.deep = String(stored.deep || '');
    }
    if (!sessions.fast) sessions.fast = legacy || newSessionId();
    if (!sessions.deep) sessions.deep = legacy || newSessionId();
    state.sessions = sessions;
    state.session = sessions[state.mode] || sessions.fast;
    store.set(sessionStoreKey(novelId), sessions);
    store.set('nb.session', state.session);
  }

  function saveSessionsForNovel() {
    if (!state.current) return;
    store.set(sessionStoreKey(state.current.id), state.sessions);
    store.set('nb.session', state.session);
  }

  // ---------------------------------------------------------------- api

  async function api(path, opts = {}) {
    const res = await fetch(path, { cache: 'no-store', ...opts });
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.json()).detail; } catch { /* ignore */ }
      throw new Error(detail || `请求失败 (${res.status})`);
    }
    const ct = res.headers.get('content-type') || '';
    return ct.includes('application/json') ? res.json() : res.text();
  }

  const jsonReq = (method, body) => ({
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });

  // ---------------------------------------------------------------- utils

  function escapeHtml(value) {
    return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function wordCount(text) {
    if (!text) return 0;
    const cjk = (text.match(/[一-鿿]/g) || []).length;
    const latin = (text.match(/[A-Za-z0-9]+/g) || []).length;
    return cjk + latin;
  }

  function truncate(text, n) {
    text = String(text || '');
    return text.length > n ? text.slice(0, n - 1) + '…' : text;
  }

  function debounce(fn, wait) {
    let timer;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), wait);
    };
  }

  function toast(message, type = '') {
    const stack = $('#toast-stack');
    const node = document.createElement('div');
    node.className = 'toast' + (type === 'error' ? ' error' : '');
    node.textContent = message;
    stack.appendChild(node);
    setTimeout(() => {
      node.style.transition = 'opacity .25s';
      node.style.opacity = '0';
      setTimeout(() => node.remove(), 260);
    }, type === 'error' ? 4200 : 2600);
  }

  function inlineMd(raw) {
    let s = escapeHtml(raw);
    s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
    return s;
  }

  function renderMarkdown(text) {
    const lines = String(text || '').split('\n');
    const out = [];
    let list = null;
    let inCode = false;
    let codeBuf = [];
    const closeList = () => { if (list) { out.push(`</${list}>`); list = null; } };

    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^```/.test(line.trim())) {
        if (inCode) {
          out.push(`<pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre>`);
          inCode = false; codeBuf = [];
        } else { closeList(); inCode = true; }
        i += 1; continue;
      }
      if (inCode) { codeBuf.push(line); i += 1; continue; }
      if (!line.trim()) { closeList(); i += 1; continue; }

      const heading = line.match(/^(#{1,4})\s+(.*)$/);
      if (heading) {
        closeList();
        const level = Math.min(4, heading[1].length + 1);
        out.push(`<h${level}>${inlineMd(heading[2])}</h${level}>`);
        i += 1; continue;
      }
      if (/^>\s?/.test(line)) {
        closeList();
        out.push(`<blockquote>${inlineMd(line.replace(/^>\s?/, ''))}</blockquote>`);
        i += 1; continue;
      }
      if (/^\s*[-*+]\s+/.test(line)) {
        if (list !== 'ul') { closeList(); out.push('<ul>'); list = 'ul'; }
        out.push(`<li>${inlineMd(line.replace(/^\s*[-*+]\s+/, ''))}</li>`);
        i += 1; continue;
      }
      if (/^\s*\d+[.、)]\s+/.test(line)) {
        if (list !== 'ol') { closeList(); out.push('<ol>'); list = 'ol'; }
        out.push(`<li>${inlineMd(line.replace(/^\s*\d+[.、)]\s+/, ''))}</li>`);
        i += 1; continue;
      }
      if (line.includes('|') && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|/.test(lines[i + 1])) {
        closeList();
        const cells = (l) => l.replace(/^\||\|$/g, '').split('|').map((c) => c.trim());
        const head = cells(line);
        const body = [];
        i += 2;
        while (i < lines.length && lines[i].includes('|')) { body.push(cells(lines[i])); i += 1; }
        out.push(
          '<table><thead><tr>' + head.map((h) => `<th>${inlineMd(h)}</th>`).join('') +
          '</tr></thead><tbody>' +
          body.map((r) => '<tr>' + r.map((c) => `<td>${inlineMd(c)}</td>`).join('') + '</tr>').join('') +
          '</tbody></table>'
        );
        continue;
      }
      closeList();
      out.push(`<p>${inlineMd(line)}</p>`);
      i += 1;
    }
    if (inCode) out.push(`<pre><code>${escapeHtml(codeBuf.join('\n'))}</code></pre>`);
    closeList();
    return out.join('');
  }

  // ---------------------------------------------------------------- theme / font

  function applyTheme() {
    document.documentElement.setAttribute('data-theme', state.theme);
  }

  function applyFont() {
    document.documentElement.style.setProperty('--editor-size', state.fontSize + 'px');
    $('#font-value').textContent = state.fontSize;
    resetEditorHeight();
  }

  // ---------------------------------------------------------------- novels

  async function refreshNovels() {
    const [novels, stats] = await Promise.all([
      api('/api/novels'),
      api('/api/stats').catch(() => null),
    ]);
    state.drafts = novels.filter((n) => n.kind === 'draft');
    state.kbs = novels.filter((n) => n.kind === 'kb');
    const kbIds = new Set(state.kbs.map((n) => n.id));
    const filteredScope = (state.kbNovelIds || []).filter((id) => kbIds.has(id));
    if (filteredScope.length !== (state.kbNovelIds || []).length) {
      state.kbNovelIds = filteredScope;
      store.set('nb.kbNovelIds', state.kbNovelIds);
    }
    renderNovelLists();
    renderKbScopeChips();
    if (stats) {
      $('#rail-stats').textContent =
        `${stats.novels} 部参考作品 · ${stats.cards} 张卡片（桥段 ${stats.beats} / 故事 ${stats.stories} / 人设 ${stats.characters}）`;
    }
  }

  function novelItem(n, active) {
    const status = n.status === 'processing' ? 'processing'
      : (n.status === 'interrupted' ? 'interrupted' : '');
    let meta;
    if (n.kind === 'kb') {
      if (status === 'processing') meta = '拆解中…';
      else if (status === 'interrupted') meta = `拆解中断 · ${n.beats || 0} 张卡`;
      else meta = `${n.beats || 0} 桥段 · ${n.stories || 0} 故事 · ${n.characters || 0} 人设 · ${n.word_count || 0} 字`;
    } else {
      meta = `${n.word_count || 0} 字`;
    }
    return `<div class="novel-item ${active ? 'active' : ''}" data-id="${n.id}">
      <button class="novel-main" type="button">
        <span class="ni-dot ${n.kind} ${status}"></span>
        <span class="ni-body">
          <span class="ni-title">${escapeHtml(n.title)}</span>
          <span class="ni-meta">${meta}</span>
        </span>
      </button>
      <button class="ni-del" type="button" data-del-novel="${n.id}" title="删除作品" aria-label="删除作品">×</button>
    </div>`;
  }

  function renderNovelLists() {
    const activeId = state.current ? state.current.id : '';
    $('#draft-list').innerHTML = state.drafts.length
      ? state.drafts.map((n) => novelItem(n, n.id === activeId)).join('')
      : '<div class="empty-note" style="padding:10px 8px">还没有作品</div>';
    $('#kb-list').innerHTML = state.kbs.length
      ? state.kbs.map((n) => novelItem(n, n.id === activeId)).join('')
      : '<div class="empty-note" style="padding:10px 8px">导入一本参考作品<br>开始拆书</div>';
  }

  async function selectNovel(id) {
    if (!id) return;
    await flushSave();
    closeReview();
    state.contextChapters = [];
    state.chapterCache = [];
    state.mentions = [];
    state.mentionBeats = [];
    renderCtxChips();
    renderMentionChips();
    $('#ctx-panel').hidden = true;
    $('#mention-panel').hidden = true;
    const novel = await api(`/api/novels/${id}`);
    state.current = novel;
    ensureSessionsForNovel(novel.id);
    state.messages = { fast: [], deep: [] };
    state.sessionList = [];
    closeSessionPanel();
    store.set('nb.lastNovel', id);
    $('#doc-title').value = novel.title;
    $('#breadcrumb').innerHTML = `<span class="crumb-dim">工作台</span><span class="crumb-sep">/</span><span class="crumb-now">${escapeHtml(novel.title)}</span>`;
    renderNovelLists();
    renderActions();
    loadMessages();
    renderChatEmpty();

    if (novel.kind === 'kb') {
      $('#file-section').hidden = true;
      state.files = null;
      state.currentFile = null;
      $('#editor-view').hidden = true;
      $('#kb-view').hidden = false;
      $('#foot-hint').textContent = '按桥段卡 / 故事卡 / 人设卡三种粒度查看';
      $('#word-count').textContent = `${novel.word_count || 0} 字`;
      $('#doc-meta').textContent =
        `${novel.chapters || 0} 章 · 桥段 ${novel.beats || 0} · 故事 ${novel.stories || 0} · 人设 ${novel.characters || 0} · 质量均分 ${novel.avg_quality || 0}`;
      $('#save-state').textContent = '参考作品';
      await loadBeats();
      syncKbJob(novel);
    } else {
      $('#editor-view').hidden = false;
      $('#kb-view').hidden = true;
      $('#foot-hint').textContent = 'Enter 自动缩进 · Tab 插入两个全角空格';
      renderActions();
      await loadWorkspace(novel);
      renderHero();
    }
    updateContextChip();
    $('#chat-input').focus({ preventScroll: true });
  }

  function renderActions() {
    const box = $('#doc-actions');
    if (!state.current) { box.innerHTML = ''; return; }
    if (state.current.kind === 'kb') {
      const job = state.current.latest_job;
      const activeJob = job && (job.status === 'queued' || job.status === 'running');
      const resumable = job && job.resumable && !activeJob && job.status !== 'done';
      const canStories = (state.current.beats || 0) > 0;
      const logBtn = `<button class="line-btn" id="btn-extract-logs">拆书日志</button>`;
      const storyBtn = canStories && !activeJob
        ? `<button class="line-btn" id="btn-rebuild-stories" title="复用已有章节和桥段卡，只重新生成故事卡">生成故事卡</button>`
        : '';
      if (activeJob) {
        box.innerHTML = `<button class="line-btn" id="btn-cancel-job">取消拆解</button>${logBtn}`;
      } else if (resumable) {
        box.innerHTML = `<button class="line-btn" id="btn-resume-job">继续拆解</button>
          <button class="line-btn" id="btn-reextract-force">从头重拆</button>${storyBtn}${logBtn}`;
      } else {
        box.innerHTML = `<button class="line-btn" id="btn-reextract">重新拆书</button>${storyBtn}${logBtn}`;
      }
      return;
    }
    box.innerHTML = `<div class="tools-wrap">
      <button class="line-btn" id="btn-tools">工具 ▾</button>
      <div class="tools-menu" id="tools-menu" hidden>
        <button data-tool="history">版本历史</button>
        <button data-tool="rules">本书规则</button>
        <button data-tool="batch">批量替换</button>
        <button data-tool="search">全书检索</button>
        <button data-tool="lint">一致性检查</button>
        <button data-tool="story">写作工程</button>
        <button data-tool="sync">同步记忆</button>
      </div>
    </div>
    <button class="line-btn" id="btn-format">一键排版</button>`;
  }

  function renderHero() {
    const hero = $('#empty-hero');
    if (!hero) return;
    const empty = !state.current || state.current.kind !== 'draft' || !$('#editor').value.trim();
    hero.classList.toggle('hidden', !empty);
  }

  // ---------------------------------------------------------------- workspace files

  async function loadWorkspace(novel) {
    state.files = null;
    state.currentFile = null;
    $('#file-list').innerHTML = '';
    $('#file-section').hidden = false;
    try {
      const res = await api(`/api/novels/${novel.id}/files`);
      state.files = res.tree;
    } catch (err) {
      toast(err.message, 'error');
      state.files = { 章节: [], 构思: [], 记忆: [], 追踪: [] };
    }
    renderFileList();
    const chapters = state.files['章节'] || [];
    const all = [
      ...chapters,
      ...(state.files['构思'] || []),
      ...(state.files['记忆'] || []),
    ];
    const last = store.get(`nb.file.${novel.id}`, '');
    const target = all.find((f) => f.path === last) || chapters[0]
      || (state.files['构思'] || [])[0];
    if (target) {
      await openFile(target.path, { force: true });
    } else {
      editor.value = '';
      resetEditorHeight();
      updateWordCount();
      updateDocMeta();
      renderHero();
      $('#save-state').textContent = '—';
    }
  }

  async function refreshFileTree() {
    if (!state.current || state.current.kind !== 'draft') return;
    try {
      const res = await api(`/api/novels/${state.current.id}/files`);
      state.files = res.tree;
      renderFileList();
    } catch { /* ignore */ }
  }

  function renderFileList() {
    const section = $('#file-section');
    const box = $('#file-list');
    if (!section || !box) return;
    if (!state.current || state.current.kind !== 'draft' || !state.files) {
      section.hidden = true;
      box.innerHTML = '';
      return;
    }
    section.hidden = false;
    const folders = ['章节', '构思', '记忆', '追踪'];
    box.innerHTML = folders.map((folder) => {
      const items = state.files[folder] || [];
      if (!items.length) return '';
      return `<div class="file-group">
        <div class="fg-title">${folder}</div>
        ${items.map((f) => `<button class="file-item ${state.currentFile && state.currentFile.path === f.path ? 'active' : ''}"
            data-file="${escapeHtml(f.path)}" title="${escapeHtml(f.path)}">
          <span class="fi-name">${escapeHtml(f.title)}</span>
          <span class="fi-words">${f.word_count || 0}</span>
        </button>`).join('')}
      </div>`;
    }).join('');
  }

  async function openFile(path, opts = {}) {
    if (!path || !state.current || state.current.kind !== 'draft') return;
    if (state.currentFile && state.currentFile.path === path && !opts.force) return;
    if (!(await flushSave())) return;
    try {
      const res = await api(
        `/api/novels/${state.current.id}/file?path=${encodeURIComponent(path)}`,
      );
      state.currentFile = {
        path: res.path,
        content: res.content,
        saved: res.content,
        title: res.path.split('/').pop().replace(/\.(md|json)$/, ''),
        folder: res.path.split('/')[0],
      };
      editor.value = res.content;
      resetEditorHeight();
      updateWordCount();
      updateDocMeta();
      renderHero();
      renderFileList();
      $('#save-state').textContent = '已保存';
      store.set(`nb.file.${state.current.id}`, res.path);
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function updateDocMeta() {
    if (!state.current || state.current.kind !== 'draft') return;
    let total = 0;
    if (state.files) {
      for (const folder of ['章节', '构思', '记忆']) {
        for (const f of (state.files[folder] || [])) total += f.word_count || 0;
      }
    }
    $('#doc-meta').textContent = state.currentFile
      ? `${state.currentFile.path} · ${wordCount(editor.value)} 字 · 全书 ${total} 字`
      : `全书 ${total} 字`;
  }

  function sanitizeFileName(name) {
    return String(name || '').replace(/[\\/:*?"<>|\n\r\t]/g, '_').trim() || '未命名';
  }

  function nextChapterTitle() {
    let max = 0;
    for (const f of state.files?.['章节'] || []) {
      const m = f.title.match(/第\s*([0-9]+)\s*[章回节卷]/);
      if (m) max = Math.max(max, Number(m[1]));
    }
    return `第${max + 1}章`;
  }

  function openNewChapter() {
    if (!state.current || state.current.kind !== 'draft') return;
    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>新增章节</h3><p>每章一个文件，文件名就是章节名。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="field">
          <label>章节名</label>
          <input id="chapter-title" type="text" value="${escapeHtml(nextChapterTitle())}" />
        </div>
        <div class="field">
          <label>开头（可选，正文不含标题行）</label>
          <textarea id="chapter-body" class="rules-text" placeholder="先把这一章的第一段写下来，也可以留空。"></textarea>
        </div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn" id="chapter-create">创建</button>
      </div>
    `);
    const root = $('#modal-root');
    root.querySelector('#chapter-title').focus();
    root.querySelector('#chapter-create').addEventListener('click', async () => {
      const title = root.querySelector('#chapter-title').value.trim() || nextChapterTitle();
      const body = root.querySelector('#chapter-body').value.trim();
      const path = `章节/${sanitizeFileName(title)}.md`;
      const content = body ? `${title}\n${body}` : `${title}\n`;
      try {
        await api(`/api/novels/${state.current.id}/files`, jsonReq('POST', { path, content }));
        closeModal();
        await refreshFileTree();
        await openFile(path, { force: true });
        toast('已新增章节');
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  async function jumpToResult(path, position, len) {
    closeModal();
    if (state.reviewEditId) closeReview();
    if (path && (!state.currentFile || state.currentFile.path !== path)) {
      await openFile(path);
    }
    jumpTo(position, len);
  }

  $('#file-list').addEventListener('click', (e) => {
    const item = e.target.closest('[data-file]');
    if (!item) return;
    const same = state.currentFile && state.currentFile.path === item.dataset.file;
    openFile(item.dataset.file, same ? { force: true } : undefined);
  });

  $('#new-chapter').addEventListener('click', openNewChapter);

  // ---------------------------------------------------------------- editor

  const editor = $('#editor');

  function autoGrow(el, opts = {}) {
    if (!el) return;
    const target = Math.max(el.scrollHeight, 260);
    const current = parseFloat(el.style.height) || 0;
    if (opts.shrink === false) {
      if (target <= current + 1) return;
      el.style.height = target + 'px';
      return;
    }
    if (Math.abs(target - current) < 1) return;
    el.style.height = target + 'px';
  }

  function resetEditorHeight() {
    editor.style.height = 'auto';
    editor.style.height = Math.max(editor.scrollHeight, 260) + 'px';
  }

  function updateWordCount() {
    const count = wordCount(editor.value);
    $('#word-count').textContent = `${count} 字`;
    if (state.current && state.current.kind === 'draft') {
      updateDocMeta();
    }
  }

  function insertAtCursor(text) {
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    editor.setRangeText(text, start, end, 'end');
    editor.dispatchEvent(new Event('input'));
  }

  editor.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Tab') {
      e.preventDefault();
      insertAtCursor('　　');
      return;
    }
    if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey && !e.shiftKey) {
      const pos = editor.selectionStart;
      const lineStart = editor.value.lastIndexOf('\n', pos - 1) + 1;
      const line = editor.value.slice(lineStart, pos);
      if (editor.selectionStart === editor.selectionEnd) {
        e.preventDefault();
        insertAtCursor(line.trim() === '' ? '\n' : '\n　　');
      }
    }
  });

  editor.addEventListener('input', () => {
    if (!state.current || state.current.kind !== 'draft') return;
    if (state.currentFile) state.currentFile.content = editor.value;
    updateWordCount();
    autoGrow(editor, { shrink: false });
    renderHero();
    scheduleSave();
    updateContextChip();
  });

  editor.addEventListener('mouseup', updateContextChip);
  editor.addEventListener('keyup', updateContextChip);

  function scheduleSave() {
    $('#save-state').textContent = '保存中…';
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => { saveNow(); }, 700);
  }

  async function saveNow() {
    if (!state.current || state.current.kind !== 'draft' || !state.currentFile) return true;
    if (state.savingPromise) await state.savingPromise;
    const file = state.currentFile;
    if (!file || !state.current || state.current.kind !== 'draft') return true;
    if (file.content === file.saved) {
      if (state.currentFile === file) $('#save-state').textContent = '已保存';
      return true;
    }
    const novelId = state.current.id;
    const path = file.path;
    const content = state.currentFile === file ? editor.value : file.content;
    file.content = content;
    state.saving = true;
    $('#save-state').textContent = '保存中…';
    let ok = false;
    const promise = (async () => {
      try {
        const updated = await api(`/api/novels/${novelId}/file`, jsonReq('PUT', {
          path, content,
        }));
        file.saved = content;
        ok = true;
        if (state.current && state.current.id === novelId) {
          state.current.word_count = updated.total_word_count;
          const entry = (state.files?.[file.folder] || [])
            .find((f) => f.path === path);
          if (entry) entry.word_count = updated.word_count;
          if (state.currentFile === file) {
            $('#save-state').textContent = '已保存';
            updateDocMeta();
          }
          const words = document.querySelector('.file-item.active .fi-words');
          if (words && state.currentFile === file) words.textContent = updated.word_count;
          const item = state.drafts.find((n) => n.id === novelId);
          if (item) {
            item.word_count = updated.total_word_count;
            const meta = document.querySelector(`.novel-item[data-id="${novelId}"] .ni-meta`);
            if (meta) meta.textContent = `${updated.total_word_count} 字`;
          }
        }
      } catch (err) {
        $('#save-state').textContent = '保存失败';
        toast(err.message, 'error');
      } finally {
        state.saving = false;
      }
    })();
    state.savingPromise = promise;
    try {
      await promise;
    } finally {
      if (state.savingPromise === promise) state.savingPromise = null;
    }
    return ok;
  }

  async function flushSave() {
    clearTimeout(state.saveTimer);
    state.saveTimer = null;
    if (state.savingPromise) await state.savingPromise;
    if (state.current && state.current.kind === 'draft' && state.currentFile
        && state.currentFile.content !== state.currentFile.saved) {
      return await saveNow();
    }
    return true;
  }

  $('#doc-title').addEventListener('change', async () => {
    if (!state.current) return;
    const title = $('#doc-title').value.trim() || '未命名作品';
    $('#doc-title').value = title;
    try {
      await api(`/api/novels/${state.current.id}`, jsonReq('PUT', { title }));
      state.current.title = title;
      $('#breadcrumb .crumb-now').textContent = title;
      await refreshNovels();
    } catch (err) { toast(err.message, 'error'); }
  });

  $('#doc-actions').addEventListener('click', async (e) => {
    if (!state.current) return;
    if (e.target.id === 'btn-tools') {
      const menu = $('#tools-menu');
      if (menu) menu.hidden = !menu.hidden;
      return;
    }
    const tool = e.target.closest('[data-tool]');
    if (tool) {
      const menu = $('#tools-menu');
      if (menu) menu.hidden = true;
      const actions = {
        history: openHistory,
        rules: openRules,
        batch: openBatchReplace,
        search: openSearch,
        lint: openLint,
        story: openStoryState,
        sync: syncMemory,
      };
      const fn = actions[tool.dataset.tool];
      if (fn) await fn();
      return;
    }
    if (e.target.id === 'btn-format') {
      try {
        await flushSave();
        const res = await api(`/api/novels/${state.current.id}/indent`, { method: 'POST' });
        if (state.current.kind === 'draft' && state.currentFile) {
          await openFile(state.currentFile.path, { force: true });
          await refreshFileTree();
        } else {
          editor.value = res.content;
          resetEditorHeight();
          updateWordCount();
        }
        $('#save-state').textContent = '已保存';
        toast('已按段落统一缩进');
      } catch (err) { toast(err.message, 'error'); }
    }
    if (e.target.id === 'btn-reextract') {
      await reextract(false);
    }
    if (e.target.id === 'btn-reextract-force') {
      await reextract(true);
    }
    if (e.target.id === 'btn-resume-job') {
      await resumeExtraction();
    }
    if (e.target.id === 'btn-cancel-job') {
      await cancelExtraction();
    }
    if (e.target.id === 'btn-extract-logs') {
      await openExtractLogs();
    }
    if (e.target.id === 'btn-rebuild-stories') {
      await rebuildStories();
    }
  });

  $('#new-novel').addEventListener('click', async () => {
    try {
      const res = await api('/api/novels', jsonReq('POST', { title: '未命名作品' }));
      await refreshNovels();
      await selectNovel(res.id);
      $('#doc-title').focus();
      $('#doc-title').select();
    } catch (err) { toast(err.message, 'error'); }
  });

  // ---------------------------------------------------------------- knowledge base

  $('#kb-query').addEventListener('input', debounce(loadBeats, 320));
  $('#kb-kind').addEventListener('change', () => {
    const isTrope = $('#kb-kind').value === 'trope';
    $('#kb-type').disabled = !isTrope;
    if (!isTrope) $('#kb-type').value = '';
    loadBeats();
  });
  $('#kb-type').addEventListener('change', loadBeats);
  $('#kb-precision').addEventListener('change', loadBeats);
  $('#kb-scope').addEventListener('change', () => {
    state.beatsAll = $('#kb-scope').value === 'all';
    loadBeats();
  });

  function fillTypeSelect() {
    const select = $('#kb-type');
    if (!state.health) return;
    select.innerHTML = '<option value="">全部类型</option>' + state.health.taxonomy
      .map((t) => `<option value="${t.name}">${t.name}</option>`).join('');
  }

  async function loadBeats() {
    if (!state.current || state.current.kind !== 'kb') return;
    const kind = $('#kb-kind').value;
    const params = new URLSearchParams({
      q: $('#kb-query').value.trim(),
      kind,
      type: kind === 'trope' ? $('#kb-type').value : '',
      min_intensity: '0',
      min_quality: '0',
      precision: $('#kb-precision').value,
      limit: '60',
    });
    if (!state.beatsAll) params.set('novel_id', state.current.id);
    try {
      const res = await api('/api/beats?' + params.toString());
      state.beats = res.results;
      renderBeats(res);
    } catch (err) { toast(err.message, 'error'); }
  }

  function renderBeats(res) {
    const grid = $('#beat-grid');
    const summary = $('#kb-summary');
    if (!res.results.length) {
      summary.textContent = `${res.label} · 没有命中`;
      const hint = state.current.status === 'processing'
        ? '这本书还在拆解中…'
        : (state.current.status === 'interrupted'
          ? '拆解中断了，点右上角「继续拆解」接着拆。'
          : '换个粒度或关键词，或点右上角「重新拆书」。');
      grid.innerHTML = `<div class="empty-note" style="grid-column:1/-1">
        没有命中卡片。${hint}
      </div>`;
      return;
    }
    const quality = res.results.reduce((s, b) => s + (b.quality || 0), 0) / res.results.length;
    summary.textContent = `${res.label} · 命中 ${res.results.length} 条 · 平均质量 ${quality.toFixed(0)} · 按可迁移性排序`;
    grid.innerHTML = res.results.map((b) => {
      const stars = Array.from({ length: 5 }, (_, i) =>
        `<i class="${i < b.intensity ? 'on' : ''}"></i>`).join('');
      const tags = (b.tags || []).slice(0, 3)
        .map((t) => `<span class="bc-tag">${escapeHtml(t)}</span>`).join('');
      const kindName = b.kind_name || '桥段卡';
      const typeLabel = b.kind === 'trope' ? (b.type_name || '') : '';
      return `<button class="beat-card" data-id="${b.id}" style="--beat-color:${b.type_color || b.kind_color}">
        <div class="bc-head">
          <span class="kind-badge" style="--kind-color:${b.kind_color || b.type_color}">${escapeHtml(kindName)}</span>
          ${typeLabel ? `<span class="beat-type">${escapeHtml(typeLabel)}</span>` : ''}
          <span class="bc-quality" title="质量分">${Math.round(b.quality || 0)}</span>
        </div>
        <div class="bc-title">${escapeHtml(b.title)}</div>
        <div class="bc-summary">${escapeHtml(b.summary)}</div>
        <div class="bc-foot">${tags}
          <span class="bc-src">《${escapeHtml(b.novel_title || '')}》</span>
        </div>
      </button>`;
    }).join('');
  }

  $('#beat-grid').addEventListener('click', (e) => {
    const card = e.target.closest('.beat-card');
    if (card) openBeatModal(card.dataset.id);
  });

  function updateKbSummary(job) {
    const summary = $('#kb-summary');
    if (!summary || !job) return;
    const pct = Math.round(Math.max(0, Math.min(1, job.progress || 0)) * 100);
    summary.textContent = `${job.message || '处理中'} · ${pct}%`;
  }

  function syncKbJob(novel) {
    if (!novel || novel.kind !== 'kb') return;
    const job = novel.latest_job;
    renderActions();
    if (!job) return;
    if (job.status === 'queued' || job.status === 'running') {
      watchJob(job.id, novel.id, { mode: 'kb' });
      return;
    }
    if (job.status === 'interrupted' || job.status === 'canceled' || job.status === 'error') {
      const summary = $('#kb-summary');
      if (summary) {
        summary.textContent = `${job.message || '拆解中断'}${job.resumable ? ' · 可继续拆解' : ''}`;
      }
    }
  }

  async function refreshKbNovel(novelId, { reloadBeats = false } = {}) {
    try {
      const novel = await api(`/api/novels/${novelId}`);
      if (!state.current || state.current.id !== novelId) return;
      state.current = novel;
      renderNovelLists();
      renderActions();
      $('#doc-meta').textContent =
        `${novel.chapters || 0} 章 · 桥段 ${novel.beats || 0} · 故事 ${novel.stories || 0} · 人设 ${novel.characters || 0} · 质量均分 ${novel.avg_quality || 0}`;
      if (reloadBeats) await loadBeats();
    } catch { /* ignore */ }
  }

  async function watchJob(jobId, novelId, opts = {}) {
    if (state.watchingJobId === jobId) return null;
    state.watchingJobId = jobId;
    try {
      const job = await pollJob(jobId, (p, msg, j) => {
        if (opts.onProgress) opts.onProgress(p, msg, j);
        if (!state.current || state.current.id !== novelId) return;
        state.current.latest_job = {
          ...(state.current.latest_job || {}),
          id: j.id,
          status: j.status,
          progress: j.progress,
          message: j.message,
          updated_at: j.updated_at,
          resumable: j.resumable,
        };
        if (opts.mode === 'kb') updateKbSummary(j);
      });
      if (state.current && state.current.id === novelId) toast(opts.doneMessage || '拆解完成');
      await refreshNovels();
      if (state.current && state.current.id === novelId) await selectNovel(novelId);
      return job;
    } catch (err) {
      const job = err.job || null;
      if (state.current && state.current.id === novelId && job) {
        state.current.latest_job = {
          id: job.id,
          status: job.status,
          progress: job.progress,
          message: job.message,
          updated_at: job.updated_at,
          resumable: job.resumable,
        };
      }
      if (err.status === 'canceled') {
        toast(job ? (job.message || '已取消') : '已取消');
      } else if (job) {
        const tail = job.resumable ? '（进度已保存，可继续拆解）' : '';
        toast((job.message || err.message || '拆解失败') + tail,
          job.status === 'interrupted' ? '' : 'error');
      } else if (!opts.quiet) {
        toast(err.message, 'error');
      }
      await refreshNovels();
      if (state.current && state.current.id === novelId) {
        await refreshKbNovel(novelId, { reloadBeats: !!(job && job.status !== 'error') });
        if (job) {
          const summary = $('#kb-summary');
          if (summary) {
            summary.textContent = `${job.message || '拆解中断'}${job.resumable ? ' · 可继续拆解' : ''}`;
          }
        }
      }
      return null;
    } finally {
      if (state.watchingJobId === jobId) state.watchingJobId = null;
    }
  }

  async function reextract(force = false) {
    if (!state.current || state.current.kind !== 'kb') return;
    const novelId = state.current.id;
    const summary = $('#kb-summary');
    if (summary) summary.textContent = force ? '已提交重新拆书任务…' : '已提交拆书任务…';
    try {
      const query = `use_llm=true${force ? '&force=true' : ''}`;
      const { job_id } = await api(`/api/kb/${novelId}/extract?${query}`, { method: 'POST' });
      if (state.current && state.current.id === novelId) {
        state.current.latest_job = {
          id: job_id,
          status: 'queued',
          progress: 0,
          message: '排队中',
          updated_at: new Date().toISOString(),
          resumable: true,
        };
        renderActions();
      }
      await refreshNovels();
      await watchJob(job_id, novelId, { mode: 'kb' });
    } catch (err) {
      if (summary) summary.textContent = '拆解失败';
      toast(err.message, 'error');
    }
  }

  async function resumeExtraction() {
    if (!state.current || state.current.kind !== 'kb') return;
    const job = state.current.latest_job;
    if (!job) return;
    const novelId = state.current.id;
    try {
      const res = await api(`/api/jobs/${job.id}/resume`, { method: 'POST' });
      if (state.current && state.current.id === novelId) {
        state.current.latest_job = {
          ...job,
          id: res.job_id,
          status: 'queued',
          message: '继续拆解…',
        };
        renderActions();
        const summary = $('#kb-summary');
        if (summary) summary.textContent = '继续拆解…';
      }
      await refreshNovels();
      await watchJob(res.job_id, novelId, { mode: 'kb' });
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function cancelExtraction() {
    if (!state.current || state.current.kind !== 'kb') return;
    const job = state.current.latest_job;
    if (!job) return;
    try {
      await api(`/api/jobs/${job.id}/cancel`, { method: 'POST' });
      toast('已请求取消，正在保存进度…');
      const summary = $('#kb-summary');
      if (summary) summary.textContent = '正在取消…';
    } catch (err) { toast(err.message, 'error'); }
  }

  async function openExtractLogs() {
    if (!state.current) return;
    let logs = [];
    try {
      const res = await api(`/api/novels/${state.current.id}/extract-logs?limit=300`);
      logs = res.logs || [];
    } catch (err) {
      toast(err.message, 'error');
      return;
    }
    const rows = logs.length ? logs.map((l) => {
      const detail = l.detail && Object.keys(l.detail).length
        ? JSON.stringify(l.detail, null, 0) : '';
      return `<div class="log-row log-${escapeHtml(l.status || 'info')}">
        <div class="log-head">
          <span class="log-time">${escapeHtml(String(l.created_at || '').replace('T', ' ').slice(0, 19))}</span>
          <span class="log-stage">${escapeHtml(l.stage || '')}</span>
          <span class="log-status">${escapeHtml(l.status || '')}</span>
        </div>
        <div class="log-msg">${escapeHtml(l.message || '')}</div>
        ${detail ? `<div class="log-detail">${escapeHtml(detail)}</div>` : ''}
      </div>`;
    }).join('') : '<div class="empty-note">还没有拆书日志。重新拆书或生成故事卡后会记录在这里。</div>';
    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>拆书日志</h3><p>记录拆书各阶段、故事卡生成/审稿/丢弃原因，便于排查问题。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="extract-log-list">${rows}</div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>关闭</button>
      </div>
    `);
  }

  async function rebuildStories() {
    if (!state.current || state.current.kind !== 'kb') return;
    const novelId = state.current.id;
    const summary = $('#kb-summary');
    if (summary) summary.textContent = '已提交生成故事卡任务…';
    try {
      const { job_id } = await api(`/api/kb/${novelId}/stories?use_llm=true`, { method: 'POST' });
      if (state.current && state.current.id === novelId) {
        state.current.latest_job = {
          id: job_id,
          status: 'queued',
          progress: 0,
          message: '生成故事卡…',
          updated_at: new Date().toISOString(),
        };
        renderActions();
      }
      await refreshNovels();
      await watchJob(job_id, novelId, { mode: 'kb', doneMessage: '故事卡生成完成' });
    } catch (err) {
      if (summary) summary.textContent = '生成故事卡失败';
      toast(err.message, 'error');
    }
  }

  // ---------------------------------------------------------------- beat modal

  async function openBeatModal(id) {
    let beat;
    try { beat = await api(`/api/beats/${id}`); }
    catch (err) { toast(err.message, 'error'); return; }

    const kind = beat.kind || 'trope';
    const payload = beat.payload || {};
    const quality = Math.round(beat.quality || 0);
    const kindColor = beat.kind_color || beat.type_color || '#7f7a6f';
    const stars = Array.from({ length: 5 }, (_, i) =>
      `<i class="${i < beat.intensity ? 'on' : ''}"></i>`).join('');
    const tags = (beat.tags || []).map((t) => `<span>${escapeHtml(t)}</span>`).join('');
    const typeBadge = kind === 'trope'
      ? `<span class="beat-type" style="--beat-color:${beat.type_color};color:${beat.type_color};background:${beat.type_color}18;border-color:${beat.type_color}33">${escapeHtml(beat.type_name)}</span>`
      : '';

    const section = (title, text) => text
      ? `<div class="bd-section"><h4>${title}</h4><p>${escapeHtml(text)}</p></div>` : '';

    let body = '';
    let citePrompt = '';
    let analyzePrompt = '';
    let actionLabel = '用这个结构写一段';

    if (kind === 'story') {
      const steps = payload.steps || [];
      const stepHtml = steps.map((s, i) => `
        <div class="story-step">
          <div class="ss-head"><b>${i + 1}</b><span>${escapeHtml(s.title || '')}</span>${s.phase ? `<em class="ss-phase">${escapeHtml(s.phase)}</em>` : ''}</div>
          <p>${escapeHtml(s.description || '')}</p>
          ${(s.substeps || []).length ? `<ul>${s.substeps.map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ul>` : ''}
        </div>`).join('');
      const lines = payload.lines || {};
      const impact = payload.impact || {};
      const quotes = (payload.quotes || []).map((q) => (typeof q === 'string' ? { text: q } : q)).filter((q) => q && q.text);
      body = `
        ${section('故事梗概', beat.summary)}
        ${section('主角目标', payload.goal)}
        <div class="bd-section"><h4>剧情链条（${steps.length} 点${steps.length < 10 ? ' · 少于 10 点，可编辑补足' : ''}）</h4><div class="story-steps">${stepHtml || '<p>（暂无分步）</p>'}</div></div>
        ${section('最终结局', payload.outcome)}
        ${(lines.bright || lines.dark) ? `<div class="bd-section"><h4>明暗双线</h4>
          ${lines.bright ? `<p><strong>明线：</strong>${escapeHtml(lines.bright)}</p>` : ''}
          ${lines.dark ? `<p><strong>暗线：</strong>${escapeHtml(lines.dark)}</p>` : ''}</div>` : ''}
        ${(impact.characters || impact.plot || impact.world) ? `<div class="bd-section"><h4>事件结果与多维影响</h4>
          ${impact.characters ? `<p><strong>角色：</strong>${escapeHtml(impact.characters)}</p>` : ''}
          ${impact.plot ? `<p><strong>剧情：</strong>${escapeHtml(impact.plot)}</p>` : ''}
          ${impact.world ? `<p><strong>格局：</strong>${escapeHtml(impact.world)}</p>` : ''}</div>` : ''}
        ${quotes.length ? `<div class="bd-section"><h4>原文摘录</h4>
          ${quotes.map((q) => `<div class="bd-excerpt bd-quote">${q.chapter ? `<div class="bd-quote-src">${escapeHtml(q.chapter)}</div>` : ''}<div>${escapeHtml(q.text)}</div></div>`).join('')}</div>` : ''}
        <div class="bd-tags">${tags}</div>`;
      citePrompt = `参考【故事卡·${beat.title}】的 10+ 剧情点、原文引用和明暗双线，按「故事卡改编」帮我设计一段适合我新书的多章剧情：保留起承转合/情绪节拍/因果链，换掉人物、世界观和事件载体；改编后再帮我匹配桥段卡细化单章爽点。`;
      analyzePrompt = `把【故事卡·${beat.title}】的 10+ 剧情点拆成可执行的分章方案：每一章的冲突、信息差、断章钩子分别怎么安排？再按「故事卡改编」换掉原书人物和世界观，我的新书设定是：`;
      actionLabel = '用这个蓝图搭卷纲';
    } else if (kind === 'character') {
      body = `
        ${section('角色定位', payload.role)}
        ${section('一句话概述', beat.summary)}
        ${section('反差在哪', payload.contrast)}
        <div class="bd-section"><h4>底线和软肋</h4>
          ${payload.wants ? `<p><strong>图什么：</strong>${escapeHtml(payload.wants)}</p>` : ''}
          ${payload.avoids ? `<p><strong>不干啥：</strong>${escapeHtml(payload.avoids)}</p>` : ''}
          ${payload.flaws ? `<p><strong>有啥毛病：</strong>${escapeHtml(payload.flaws)}</p>` : ''}
        </div>
        <div class="bd-section"><h4>说话办事的习惯</h4>
          ${payload.speech ? `<p><strong>说话：</strong>${escapeHtml(payload.speech)}</p>` : ''}
          ${payload.action ? `<p><strong>办事：</strong>${escapeHtml(payload.action)}</p>` : ''}
        </div>
        ${section('在书里干啥用', payload.usage)}
        ${(payload.evidence || []).length ? `<div class="bd-section"><h4>原文佐证</h4>
          ${payload.evidence.map((e) => `<div class="bd-excerpt">${escapeHtml(e)}</div>`).join('')}</div>` : ''}
        <div class="bd-tags">${tags}</div>`;
      citePrompt = `参考【人设卡·${beat.title}】的行为逻辑，帮我设计一个适合我新书的人物。保留“表面怎样→实际怎样→遇事怎么做”，换掉身份、外貌和世界观。`;
      analyzePrompt = `用【人设卡·${beat.title}】这个人物写一场戏：设计一个能同时展现他的反差、软肋和办事习惯的具体场景。我的新书设定是：`;
      actionLabel = '用这个人设写一场戏';
    } else {
      body = `
        ${section('桥段梗概', beat.summary)}
        ${section('情绪钩子', payload.hook)}
        ${section('核心冲突', payload.conflict)}
        ${section('爽点释放', payload.release)}
        ${section('局部闭环', payload.loop)}
        ${section('爽感机制', beat.mechanism)}
        ${section('可迁移模板', beat.template)}
        <div class="bd-section"><h4>原文场景</h4><div class="bd-excerpt">${escapeHtml(beat.scene_text || beat.excerpt || '')}</div></div>
        <div class="bd-tags">${tags}</div>`;
      citePrompt = `参考【${beat.type_name || '桥段'}·${beat.title}】的结构，帮我设计一段适合我新书的类似桥段。只保留“压制→反转→反应”的节奏，换掉人物和世界观。`;
      analyzePrompt = `把【${beat.title}】这个桥段拆成可执行的写作步骤：需要哪些前置铺垫、反转底牌、旁观者反应？我的主角设定是：`;
    }

    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <div class="bd-head">
            <span class="kind-badge" style="--kind-color:${kindColor}">${escapeHtml(beat.kind_name || '桥段卡')}</span>
            ${typeBadge}
            <span class="bc-quality" title="质量分">${quality}</span>
            <span class="beat-int">${stars}</span>
            <span style="font-size:11px;color:var(--muted)">强度 ${beat.intensity}/5</span>
          </div>
          <h3 class="bd-title">${escapeHtml(beat.title)}</h3>
          <div class="bd-src">《${escapeHtml(beat.novel_title || '')}》 ${escapeHtml(beat.chapter_title || '')}</div>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body beat-detail">${body}</div>
      <div class="modal-foot">
        ${kind === 'story' ? `<button class="line-btn" data-action="edit">编辑故事卡</button>` : ''}
        <button class="line-btn" data-action="analyze">${actionLabel}</button>
        <button class="primary-btn" data-action="cite">引用到对话</button>
      </div>
    `, { wide: true });

    const root = $('#modal-root');
    const editBtn = root.querySelector('[data-action="edit"]');
    if (editBtn) editBtn.addEventListener('click', () => openStoryEditor(beat));
    root.querySelector('[data-action="cite"]').addEventListener('click', () => {
      closeModal();
      switchMode('deep');
      const input = $('#chat-input');
      input.value = citePrompt;
      autoGrowChat();
      input.focus();
    });
    root.querySelector('[data-action="analyze"]').addEventListener('click', () => {
      closeModal();
      switchMode('deep');
      const input = $('#chat-input');
      input.value = analyzePrompt;
      autoGrowChat();
      input.focus();
    });
  }

  function storyEditorStepHtml(step, idx) {
    const phase = step.phase || '';
    const phaseOptions = ['', '起', '承', '转', '合'].map((p) =>
      `<option value="${p}" ${p === phase ? 'selected' : ''}>${p || '阶段'}</option>`).join('');
    return `<div class="sf-step" data-step>
      <div class="sf-step-head">
        <span class="sf-step-no">${idx + 1}</span>
        <select data-field="phase">${phaseOptions}</select>
        <input data-field="title" placeholder="剧情点标题" value="${escapeHtml(step.title || '')}" />
        <button class="ghost-btn" type="button" data-remove-step>删除</button>
      </div>
      <textarea data-field="description" rows="3" placeholder="写清谁因为什么做了什么、对方什么反应、导致什么后果（80-180 字）">${escapeHtml(step.description || '')}</textarea>
      <textarea data-field="substeps" rows="2" placeholder="关键细节/台词/伏笔，每行一条（可选）">${escapeHtml((step.substeps || []).join('\n'))}</textarea>
    </div>`;
  }

  function storyEditorQuoteHtml(quote) {
    const item = typeof quote === 'string' ? { text: quote } : (quote || {});
    return `<div class="sf-quote" data-quote>
      <input data-field="chapter" placeholder="章节（可选）" value="${escapeHtml(item.chapter || '')}" />
      <textarea data-field="text" rows="2" placeholder="逐字摘录原文短句（8-60 字）">${escapeHtml(item.text || '')}</textarea>
      <button class="ghost-btn" type="button" data-remove-quote>删除</button>
    </div>`;
  }

  function openStoryEditor(beat) {
    const payload = beat.payload || {};
    const steps = payload.steps || [];
    const quotes = payload.quotes || [];
    const lines = payload.lines || {};
    const impact = payload.impact || {};
    const intensity = Number(beat.intensity || 3);
    const intensityOptions = [1, 2, 3, 4, 5].map((n) =>
      `<option value="${n}" ${n === intensity ? 'selected' : ''}>${n}</option>`).join('');
    const modal = openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <h3>编辑故事卡</h3>
          <p>至少 10 个剧情点；用网文语言写清剧情，可附原文摘录。保存后立即生效并重建检索索引。</p>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body story-form">
        <div class="sf-grid">
          <label class="sf-field wide"><span>标题</span><input id="sf-title" value="${escapeHtml(beat.title || '')}" /></label>
          <label class="sf-field"><span>强度（1-5）</span><select id="sf-intensity">${intensityOptions}</select></label>
          <label class="sf-field wide"><span>主角目标</span><input id="sf-goal" value="${escapeHtml(payload.goal || '')}" /></label>
          <label class="sf-field wide"><span>故事梗概（用网文语言讲清起因→目标→阻碍→转折→结局）</span><textarea id="sf-summary" rows="4">${escapeHtml(beat.summary || '')}</textarea></label>
          <label class="sf-field wide"><span>最终结局</span><textarea id="sf-outcome" rows="2">${escapeHtml(payload.outcome || '')}</textarea></label>
          <label class="sf-field"><span>明线</span><input id="sf-bright" value="${escapeHtml(lines.bright || '')}" /></label>
          <label class="sf-field"><span>暗线</span><input id="sf-dark" value="${escapeHtml(lines.dark || '')}" /></label>
          <label class="sf-field"><span>角色影响</span><input id="sf-impact-characters" value="${escapeHtml(impact.characters || '')}" /></label>
          <label class="sf-field"><span>剧情影响</span><input id="sf-impact-plot" value="${escapeHtml(impact.plot || '')}" /></label>
          <label class="sf-field"><span>格局影响</span><input id="sf-impact-world" value="${escapeHtml(impact.world || '')}" /></label>
          <label class="sf-field wide"><span>标签（逗号分隔）</span><input id="sf-tags" value="${escapeHtml((beat.tags || []).join('，'))}" /></label>
        </div>
        <div class="sf-head">
          <h4>剧情点 <span id="sf-step-count">${steps.length}</span> 点 · 至少 10 点</h4>
          <button class="line-btn" type="button" id="sf-add-step">＋ 添加剧情点</button>
        </div>
        <div id="sf-steps" class="sf-steps">${steps.map(storyEditorStepHtml).join('')}</div>
        <div class="sf-head">
          <h4>原文摘录</h4>
          <button class="line-btn" type="button" id="sf-add-quote">＋ 添加引用</button>
        </div>
        <div id="sf-quotes" class="sf-quotes">${quotes.map(storyEditorQuoteHtml).join('')}</div>
        <div id="sf-status" class="muted"></div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn" id="sf-save">保存故事卡</button>
      </div>
    `, { wide: true });

    const stepsBox = modal.querySelector('#sf-steps');
    const quotesBox = modal.querySelector('#sf-quotes');
    const updateCount = () => {
      const el = modal.querySelector('#sf-step-count');
      if (el) el.textContent = String(stepsBox.querySelectorAll('[data-step]').length);
    };
    modal.querySelector('#sf-add-step').addEventListener('click', () => {
      const wrap = document.createElement('div');
      wrap.innerHTML = storyEditorStepHtml({ phase: '', title: '', description: '', substeps: [] }, stepsBox.querySelectorAll('[data-step]').length);
      stepsBox.appendChild(wrap.firstElementChild);
      updateCount();
    });
    modal.querySelector('#sf-add-quote').addEventListener('click', () => {
      const wrap = document.createElement('div');
      wrap.innerHTML = storyEditorQuoteHtml({});
      quotesBox.appendChild(wrap.firstElementChild);
    });
    modal.addEventListener('click', (e) => {
      const rs = e.target.closest('[data-remove-step]');
      if (rs) { rs.closest('[data-step]').remove(); updateCount(); return; }
      const rq = e.target.closest('[data-remove-quote]');
      if (rq) { rq.closest('[data-quote]').remove(); }
    });
    modal.querySelector('#sf-save').addEventListener('click', async () => {
      const status = modal.querySelector('#sf-status');
      const val = (sel) => {
        const el = modal.querySelector(sel);
        return el ? el.value.trim() : '';
      };
      const stepsData = [...stepsBox.querySelectorAll('[data-step]')].map((node) => ({
        phase: node.querySelector('[data-field="phase"]').value,
        title: node.querySelector('[data-field="title"]').value.trim(),
        description: node.querySelector('[data-field="description"]').value.trim(),
        substeps: node.querySelector('[data-field="substeps"]').value
          .split('\n').map((x) => x.trim()).filter(Boolean),
      })).filter((x) => x.title || x.description);
      if (stepsData.length < 10) {
        status.textContent = `故事卡至少需要 10 个剧情点（当前 ${stepsData.length} 个）`;
        status.className = 'err';
        return;
      }
      const quotesData = [...quotesBox.querySelectorAll('[data-quote]')].map((node) => ({
        chapter: node.querySelector('[data-field="chapter"]').value.trim(),
        text: node.querySelector('[data-field="text"]').value.trim(),
      })).filter((q) => q.text);
      const body = {
        title: val('#sf-title'),
        summary: val('#sf-summary'),
        goal: val('#sf-goal'),
        outcome: val('#sf-outcome'),
        steps: stepsData,
        lines: { bright: val('#sf-bright'), dark: val('#sf-dark') },
        impact: {
          characters: val('#sf-impact-characters'),
          plot: val('#sf-impact-plot'),
          world: val('#sf-impact-world'),
        },
        quotes: quotesData,
        tags: val('#sf-tags'),
        intensity: Number(modal.querySelector('#sf-intensity').value || 3),
      };
      const btn = modal.querySelector('#sf-save');
      btn.disabled = true;
      status.textContent = '保存中…';
      status.className = 'muted';
      try {
        const updated = await api(`/api/beats/${beat.id}`, jsonReq('PUT', body));
        toast('故事卡已保存');
        await loadBeats();
        openBeatModal(updated.id);
      } catch (err) {
        status.textContent = `保存失败：${err.message}`;
        status.className = 'err';
        btn.disabled = false;
      }
    });
  }

  // ---------------------------------------------------------------- chat

  const chatScroll = $('#chat-scroll');
  const messagesBox = $('#messages');
  const chatInput = $('#chat-input');

  const TOOL_LABELS = {
    search_beats: '检索知识库',
    read_beat: '读取爽点卡',
    list_beat_types: '读取分类体系',
    analyze_draft: '分析草稿',
    read_draft: '读取正文',
    list_chapters: '查看章节',
    read_chapter: '读取章节',
    read_chapters: '批量读取章节',
    list_files: '查看文件',
    read_file: '读取文件',
    read_files: '批量读取文件',
    read_beats: '批量读取卡片',
    workspace_status: '检查设定',
    recall: '回忆设定',
    list_skills: '查看技能',
    read_skill: '读取技能',
    write_skill: '更新技能',
    list_roles: '查看角色',
    read_role: '读取角色',
    list_tool_defs: '查看工具定义',
    read_tool_def: '读取工具定义',
    editor_review: '审稿体检',
    story_pre_write: '写前检查',
    story_post_check: '写后体检',
    update_story_tracking: '更新追踪',
    search_book: '全书检索',
    consistency_check: '一致性检查',
    web_search: '联网搜索',
    plot_outline: '生成分章大纲',
    propose_edit: '提交改稿',
    propose_chapter_edits: '提交定向改稿',
    add_chapter: '新增章节',
    delete_chapter: '删除章节',
    batch_replace: '批量替换',
    write_file: '改写文件',
    create_file: '新建文件',
    delete_file: '删除文件',
    save_inspiration: '保存灵感',
    kb_overview: '查看知识库',
    match_story_cards: '匹配故事卡',
    update_story_card: '编辑故事卡',
  };

  function msgKey(mode = state.mode, sessionId = state.session) {
    const novelId = state.current ? state.current.id : 'none';
    return `nb.msgs.${novelId}.${sessionId || 'none'}.${mode}`;
  }

  function loadMessages() {
    if (!state.current) {
      state.messages[state.mode] = [];
      renderMessages();
      return;
    }
    const legacyKey = `nb.msgs.${state.current.id}.${state.mode}`;
    const legacy = store.get(legacyKey, null);
    if (legacy !== null) {
      if (store.get(msgKey(), null) === null) store.set(msgKey(), legacy);
      store.del(legacyKey);
    }
    const stored = store.get(msgKey(), []);
    state.messages[state.mode] = Array.isArray(stored) ? stored : [];
    renderMessages();
    updateSessionUi();
    hydrateMessagesFromServer();
  }

  function saveMessages() {
    if (!state.current) return;
    store.set(msgKey(), state.messages[state.mode] || []);
  }

  function historyQuery() {
    const params = new URLSearchParams({
      session_id: state.session,
      novel_id: state.current ? state.current.id : '',
      mode: state.mode,
    });
    return params.toString();
  }

  function serverMessageToLocal(row) {
    const msg = { role: row.role, content: row.content };
    const meta = row.meta && typeof row.meta === 'object' ? row.meta : {};
    if (Array.isArray(meta.tools) && meta.tools.length) msg.tools = meta.tools;
    if (Array.isArray(meta.refs) && meta.refs.length) msg.refs = meta.refs;
    if (Array.isArray(meta.edits) && meta.edits.length) msg.edits = meta.edits;
    return msg;
  }

  function mergeServerMessage(local, server) {
    if (!local) return server;
    if (!server) return local;
    const out = { ...server, ...local };
    if (!Array.isArray(local.tools) && Array.isArray(server.tools)) out.tools = server.tools;
    if (!Array.isArray(local.refs) && Array.isArray(server.refs)) out.refs = server.refs;
    if (!Array.isArray(local.edits) && Array.isArray(server.edits)) out.edits = server.edits;
    return out;
  }

  async function hydrateMessagesFromServer() {
    if (!state.current) return;
    const novelId = state.current.id;
    const mode = state.mode;
    const sessionId = state.session;
    let rows;
    try {
      rows = await api(`/api/history?${historyQuery()}&limit=80`);
    } catch { return; }
    if (!state.current || state.current.id !== novelId
        || state.mode !== mode || state.session !== sessionId) return;
    const serverMsgs = (rows || []).map(serverMessageToLocal);
    if (!serverMsgs.length) return;
    const local = state.messages[mode] || [];
    if (!local.length) {
      state.messages[mode] = serverMsgs;
      saveMessages();
      renderMessages();
      return;
    }
    if (serverMsgs.length >= local.length) {
      const offset = serverMsgs.length - local.length;
      const tail = serverMsgs.slice(offset);
      const same = tail.every((m, i) =>
        m.role === local[i].role && m.content === local[i].content);
      if (same) {
        const merged = serverMsgs.slice(0, offset)
          .concat(tail.map((m, i) => mergeServerMessage(local[i], m)));
        if (JSON.stringify(merged) !== JSON.stringify(local)) {
          state.messages[mode] = merged;
          saveMessages();
          renderMessages();
        }
      } else if (serverMsgs.length > local.length) {
        state.messages[mode] = serverMsgs;
        saveMessages();
        renderMessages();
      }
    }
  }

  function renderChatEmpty() {
    const empty = !state.messages[state.mode].length;
    $('#chat-empty').style.display = empty ? '' : 'none';
    const isDeep = state.mode === 'deep';
    const scopeCount = state.kbNovelIds.length;
    $('#chat-empty-desc').textContent = isDeep
      ? `深度模式已连接网文知识库${scopeCount ? `（限定 ${scopeCount} 部参考作品）` : ''}。要参考桥段、找同类结构，直接问；选中正文说「润色这段」，改动会以逐段差异提交到编辑器。`
      : '快速模式聚焦写作本身，不调用知识库。选中正文说「润色这段」，改动会以逐段差异提交到编辑器。';
  }

  function renderMessages() {
    messagesBox.innerHTML = '';
    state.messages[state.mode].forEach((msg) => {
      messagesBox.appendChild(messageNode(msg));
    });
    renderChatEmpty();
    updateAcceptAllButton();
    scrollChatToBottom(true);
  }

  function editHasPending(edit) {
    if (!edit) return false;
    if ((edit.op || 'edit') === 'edit') {
      return (edit.hunks || []).some((h) => h.state !== 'accepted');
    }
    return edit.state !== 'accepted';
  }

  function pendingSessionEdits() {
    const out = [];
    const seen = new Set();
    for (const msg of state.messages[state.mode] || []) {
      for (const edit of (msg.edits || [])) {
        if (!edit || seen.has(edit.id)) continue;
        seen.add(edit.id);
        if (editHasPending(edit)) out.push(edit);
      }
    }
    return out;
  }

  function updateAcceptAllButton() {
    const btn = $('#chat-accept-all');
    if (!btn) return;
    const editable = state.current && state.current.kind === 'draft';
    const count = editable ? pendingSessionEdits().length : 0;
    btn.hidden = count === 0;
    btn.disabled = state.acceptingAll || state.streaming;
    btn.textContent = state.acceptingAll ? '接受中…' : `✓ 全部接受${count ? `（${count}）` : ''}`;
    btn.title = count
      ? `接受本次会话中的 ${count} 项待确认修改`
      : '本次会话没有待确认修改';
  }

  function updateSessionUi() {
    const panel = $('#session-panel');
    if (panel && !panel.hidden) renderSessionList();
    updateAcceptAllButton();
  }

  function formatSessionTime(value) {
    if (!value) return '';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return String(value).replace('T', ' ').slice(0, 16);
    const pad = (n) => String(n).padStart(2, '0');
    const now = new Date();
    const sameDay = d.getFullYear() === now.getFullYear()
      && d.getMonth() === now.getMonth()
      && d.getDate() === now.getDate();
    const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    return sameDay ? time : `${d.getMonth() + 1}/${d.getDate()} ${time}`;
  }

  function renderSessionList() {
    const box = $('#session-list');
    if (!box) return;
    const list = state.sessionList || [];
    if (!list.length) {
      box.innerHTML = '<div class="empty-note" style="padding:10px 8px">还没有历史会话，发送第一条消息后会记录在这里。</div>';
      return;
    }
    box.innerHTML = list.map((s) => {
      const active = s.id === state.session && s.mode === state.mode;
      const modeLabel = s.mode === 'deep' ? '深度' : '快速';
      return `<button class="session-item ${active ? 'active' : ''}" type="button"
        data-session-id="${escapeHtml(s.id)}" data-session-mode="${escapeHtml(s.mode || 'fast')}">
        <div class="session-item-top">
          <span class="session-item-title">${escapeHtml(s.title || '新会话')}</span>
          <span class="session-mode">${modeLabel}</span>
        </div>
        <div class="session-item-preview">${escapeHtml(s.preview || '')}</div>
        <div class="session-item-meta">${escapeHtml(formatSessionTime(s.updated_at))} · ${Number(s.message_count || 0)} 条</div>
      </button>`;
    }).join('');
  }

  async function loadSessionList() {
    if (!state.current) return;
    const box = $('#session-list');
    if (box) box.innerHTML = '<div class="empty-note" style="padding:10px 8px">加载中…</div>';
    try {
      const rows = await api(`/api/sessions?novel_id=${encodeURIComponent(state.current.id)}`);
      state.sessionList = Array.isArray(rows) ? rows : [];
      renderSessionList();
    } catch (err) {
      if (box) box.innerHTML = `<div class="empty-note" style="padding:10px 8px">加载失败：${escapeHtml(err.message)}</div>`;
    }
  }

  async function openSessionPanel() {
    if (!state.current) return;
    const panel = $('#session-panel');
    if (!panel) return;
    panel.hidden = false;
    await loadSessionList();
  }

  function closeSessionPanel() {
    const panel = $('#session-panel');
    if (panel) panel.hidden = true;
  }

  async function openSession(sessionId, mode) {
    if (!sessionId || state.streaming) return;
    const nextMode = mode === 'deep' ? 'deep' : 'fast';
    await flushSave();
    closeReview();
    state.sessions[nextMode] = sessionId;
    state.mode = nextMode;
    state.session = sessionId;
    saveSessionsForNovel();
    store.set('nb.mode', nextMode);
    state.messages = { fast: [], deep: [] };
    applyModeUi();
    closeSessionPanel();
    loadMessages();
    toast('已切换会话，可继续对话');
    $('#chat-input').focus({ preventScroll: true });
  }

  function startNewSession() {
    if (state.streaming) return;
    if (!state.current) { toast('先选择或新建一部作品', 'error'); return; }
    const id = newSessionId();
    state.sessions[state.mode] = id;
    state.session = id;
    saveSessionsForNovel();
    state.messages = { fast: [], deep: [] };
    state.sessionList = [];
    closeReview();
    closeSessionPanel();
    renderMessages();
    updateSessionUi();
    toast('已开始新会话，旧会话保留在历史会话中');
    $('#chat-input').focus({ preventScroll: true });
  }

  function applyModeUi() {
    $$('#mode-switch button').forEach((b) => b.classList.toggle('active', b.dataset.mode === state.mode));
    renderKbScopeChips();
    if (state.mode !== 'deep') {
      $('#mode-desc').textContent = '快速对话：聚焦写作本身，不调用知识库。';
    }
  }

  function toolRow(msg) {
    if (!msg.tools || !msg.tools.length) return '';
    return '<div class="tool-row">' + msg.tools.map((t) =>
      `<span class="tool-chip ${t.done ? 'done' : ''}">${t.done ? '✓' : '<i class="spin"></i>'}${escapeHtml(TOOL_LABELS[t.name] || t.name || '工具')}</span>`
    ).join('') + '</div>';
  }

  function refsRow(msg) {
    if (!msg.refs || !msg.refs.length) return '';
    return '<div class="refs">' + msg.refs.map((r) => {
      const label = r.kind && r.kind !== 'trope' ? (r.kind_name || r.kind) : (r.type_name || '');
      return `<button class="ref-chip" data-beat="${r.id}" title="查看卡片">${escapeHtml(label)} · ${escapeHtml(truncate(r.title || '', 22))}</button>`;
    }).join('') + '</div>';
  }

  // ---------------------------------------------------------------- edit proposals

  function hunkLabel(h) {
    const opLabel = { replace: '改写', delete: '删除', insert: '新增' }[h.op] || '改动';
    if (!h.old_count) {
      return h.old_start === 0 ? `${opLabel} · 开头` : `${opLabel} · 第 ${h.old_start} 段后`;
    }
    return `${opLabel} · 第 ${h.old_start + 1} 段`;
  }

  function hunkHtml(h) {
    const state = h.state || 'pending';
    const oldBlock = h.old_count
      ? `<div class="hunk-line hunk-old">${escapeHtml(h.old.join('\n'))}</div>` : '';
    const newBlock = h.new.length
      ? `<div class="hunk-line hunk-new">${escapeHtml(h.new.join('\n'))}</div>` : '';
    const chip = state === 'accepted'
      ? '<span class="hunk-state ok">已接受</span>'
      : state === 'rejected'
        ? '<span class="hunk-state no">已忽略</span>'
        : '';
    const buttons = state === 'pending'
      ? '<button class="hunk-btn accept" data-hunk-act="accept">接受</button>' +
        '<button class="hunk-btn reject" data-hunk-act="reject">忽略</button>'
      : '<button class="hunk-btn" data-hunk-act="reset">撤销</button>';
    return `<div class="hunk ${state}" data-hunk="${h.id}">
      <div class="hunk-head">
        <span class="hunk-label">${hunkLabel(h)}</span>${chip}
        <span class="hunk-btns">${buttons}</span>
      </div>
      <div class="hunk-body">${oldBlock}${newBlock}</div>
    </div>`;
  }

  function editSummary(edit) {
    const op = edit.op || 'edit';
    if (op !== 'edit') {
      const st = edit.state || 'pending';
      if (op === 'create') {
        return st === 'accepted' ? '已创建' : st === 'rejected' ? '已忽略' : '新建文件待确认';
      }
      if (op === 'delete') {
        return st === 'accepted' ? '已删除' : st === 'rejected' ? '已忽略' : '删除文件待确认';
      }
      return st === 'accepted' ? '已批量替换'
        : st === 'rejected' ? '已忽略'
          : `${(edit.files || []).length} 个文件待确认`;
    }
    const total = edit.hunks.length;
    const accepted = edit.hunks.filter((h) => h.state === 'accepted').length;
    if (accepted === total) return '已全部接受，改动已写入正文';
    if (accepted === 0) return `共 ${total} 段改动，尚未接受`;
    return `已接受 ${accepted}/${total} 段`;
  }

  function editTargetLabel(edit) {
    if (edit.path) return edit.path;
    if (edit.target === 'chapter') {
      const n = Number.isInteger(edit.chapter_index) ? edit.chapter_index + 1 : '?';
      return `第 ${n} 章`;
    }
    return edit.target === 'selection' ? '选中内容' : '全文';
  }

  function opCard(edit) {
    const op = edit.op;
    const st = edit.state || 'pending';
    const title = op === 'create' ? '新建文件' : op === 'delete' ? '删除文件' : '批量替换';
    let body = '';
    if (op === 'create') {
      body = `<div class="ec-op">新建 <code>${escapeHtml(edit.path)}</code>` +
        `${edit.new_text ? ` · ${wordCount(edit.new_text)} 字` : ''}</div>`;
    } else if (op === 'delete') {
      body = `<div class="ec-op">删除 <code>${escapeHtml(edit.path)}</code>` +
        ` · ${wordCount(edit.old_text)} 字</div>`;
    } else {
      body = `<div class="ec-op">${(edit.files || []).map((f) =>
        `<div class="ec-op-row">${escapeHtml(f.path)} · ${f.count} 处</div>`).join('')}</div>`;
    }
    const actions = st === 'pending'
      ? '<button class="ec-btn" data-edit-act="accept">接受</button>' +
        '<button class="ec-btn ghost" data-edit-act="reject">忽略</button>'
      : `<span class="hunk-state ${st === 'accepted' ? 'ok' : 'no'}">` +
        `${st === 'accepted' ? '已接受' : '已忽略'}</span>`;
    return `<div class="edit-card" data-edit="${edit.id}">
      <div class="ec-head">
        <span class="ec-icon">✎</span>
        <span class="ec-title">${title}</span>
        <span class="ec-count">${escapeHtml(editSummary(edit))}</span>
        <span class="ec-actions">${actions}</span>
      </div>
      ${edit.note ? `<div class="ec-note">${escapeHtml(edit.note)}</div>` : ''}
      ${body}
    </div>`;
  }

  function editCard(edit) {
    if ((edit.op || 'edit') !== 'edit') return opCard(edit);
    const targetLabel = editTargetLabel(edit);
    return `<div class="edit-card" data-edit="${edit.id}">
      <div class="ec-head">
        <span class="ec-icon">✎</span>
        <span class="ec-title">建议改动</span>
        <span class="ec-target">${escapeHtml(targetLabel)}</span>
        <span class="ec-count" data-ec-count>${escapeHtml(editSummary(edit))}</span>
        <span class="ec-actions">
          <button class="ec-btn" data-edit-act="accept-all">全部接受</button>
          <button class="ec-btn ghost" data-edit-act="reject-all">全部放弃</button>
        </span>
      </div>
      ${edit.note ? `<div class="ec-note">${escapeHtml(edit.note)}</div>` : ''}
      <div class="ec-hunks">${edit.hunks.map(hunkHtml).join('')}</div>
    </div>`;
  }

  function editsRow(msg) {
    if (!msg.edits || !msg.edits.length) return '';
    return msg.edits.map(editCard).join('');
  }

  function reconstructEdit(edit) {
    const oldLines = edit.old_text.split('\n');
    const out = [];
    let cursor = 0;
    for (const h of edit.hunks) {
      while (cursor < h.old_start) out.push(oldLines[cursor++]);
      if (h.state === 'accepted') out.push(...h.new);
      else out.push(...oldLines.slice(h.old_start, h.old_start + h.old_count));
      cursor = h.old_start + h.old_count;
    }
    while (cursor < oldLines.length) out.push(oldLines[cursor++]);
    return out.join('\n');
  }

  async function applyTextEdit(edit) {
    const path = edit.path || '';
    const openPath = state.currentFile ? state.currentFile.path : '';

    if (path && path !== openPath) {
      let current;
      try {
        current = await api(
          `/api/novels/${state.current.id}/file?path=${encodeURIComponent(path)}`,
        );
      } catch (err) { toast(err.message, 'error'); return false; }
      const full = edit.file_text != null ? edit.file_text : edit.old_text;
      const expected = edit.current_text != null ? edit.current_text : full;
      if (current.content !== expected) {
        toast('文件已被修改，改动基于旧版本，请重新生成', 'error');
        return false;
      }
      const segment = reconstructEdit(edit);
      let next;
      if (edit.old_text === full) {
        next = segment;
      } else {
        const start = Number.isInteger(edit.range_start) ? edit.range_start : 0;
        const end = Number.isInteger(edit.range_end) ? edit.range_end : full.length;
        next = full.slice(0, start) + segment + full.slice(end);
      }
      try {
        const res = await api(`/api/novels/${state.current.id}/file`, jsonReq('PUT', {
          path, content: next, base: full,
        }));
        edit.current_text = next;
        state.current.word_count = res.total_word_count;
        await refreshFileTree();
        await refreshChapters();
        await openFile(path, { force: true });
        toast(`已写入 ${path}`);
        return true;
      } catch (err) { toast(err.message, 'error'); return false; }
    }

    const text = reconstructEdit(edit);
    const base = edit.current_text != null ? edit.current_text : edit.old_text;
    let start = -1;
    let anchorLen = base.length;

    if (Number.isInteger(edit.current_start) && Number.isInteger(edit.current_end)
        && editor.value.slice(edit.current_start, edit.current_end) === base) {
      start = edit.current_start;
    } else if (Number.isInteger(edit.range_start) && Number.isInteger(edit.range_end)
        && editor.value.slice(edit.range_start, edit.range_end) === base) {
      start = edit.range_start;
    } else {
      start = editor.value.indexOf(base);
      if (start === -1) {
        start = editor.value.indexOf(edit.old_text);
        anchorLen = edit.old_text.length;
      }
    }
    if (start === -1) {
      toast('找不到原文位置，正文可能已被改动，请重新生成建议', 'error');
      return false;
    }

    editor.value = editor.value.slice(0, start) + text + editor.value.slice(start + anchorLen);
    edit.current_text = text;
    edit.current_start = start;
    edit.current_end = start + text.length;
    editor.dispatchEvent(new Event('input'));
    autoGrow(editor, { shrink: false });
    if (!(await saveNow())) return false;
    await refreshFileTree();
    await refreshChapters();
    updateDocMeta();
    return true;
  }

  async function applyCreate(edit) {
    try {
      const res = await api(`/api/novels/${state.current.id}/files`, jsonReq('POST', {
        path: edit.path,
        content: edit.new_text || '',
      }));
      state.current.word_count = res.total_word_count;
      await refreshFileTree();
      await refreshChapters();
      if (edit.path) await openFile(edit.path, { force: true });
      toast(`已新建 ${edit.path}`);
      return true;
    } catch (err) { toast(err.message, 'error'); return false; }
  }

  async function applyDelete(edit) {
    const wasOpen = state.currentFile && state.currentFile.path === edit.path;
    try {
      const res = await api(
        `/api/novels/${state.current.id}/file?path=${encodeURIComponent(edit.path)}`,
        { method: 'DELETE' },
      );
      state.current.word_count = res.total_word_count;
      await refreshFileTree();
      if (wasOpen) {
        state.currentFile = null;
        editor.value = '';
        updateWordCount();
        renderHero();
        const next = (state.files['章节'] || [])[0] || (state.files['构思'] || [])[0];
        if (next) await openFile(next.path, { force: true });
      }
      await refreshChapters();
      toast(`已删除 ${edit.path}`);
      return true;
    } catch (err) { toast(err.message, 'error'); return false; }
  }

  async function applyBatch(edit) {
    let applied = 0;
    for (const change of edit.files || []) {
      try {
        const res = await api(`/api/novels/${state.current.id}/file`, jsonReq('PUT', {
          path: change.path,
          content: change.new_text,
          base: change.old_text,
        }));
        state.current.word_count = res.total_word_count;
        applied += 1;
      } catch (err) {
        toast(`${change.path} 写入失败：${err.message}`, 'error');
      }
    }
    await refreshFileTree();
    await refreshChapters();
    if (state.currentFile) {
      const exists = (state.files[state.currentFile.folder] || [])
        .some((f) => f.path === state.currentFile.path);
      if (exists) {
        if (applied) await openFile(state.currentFile.path, { force: true });
      } else {
        state.currentFile = null;
        editor.value = '';
        updateWordCount();
      }
    }
    if (applied) toast(`已替换 ${applied} 个文件`);
    return applied > 0;
  }

  async function applyEdit(edit) {
    if (!state.current || state.current.kind !== 'draft') {
      toast('改稿只能应用到「我的作品」，参考作品不可编辑', 'error');
      return false;
    }
    const op = edit.op || 'edit';
    if (op === 'create') return applyCreate(edit);
    if (op === 'delete') return applyDelete(edit);
    if (op === 'batch') return applyBatch(edit);
    return applyTextEdit(edit);
  }

  function findEdit(editId) {
    for (const mode of ['fast', 'deep']) {
      for (const msg of state.messages[mode] || []) {
        const edit = (msg.edits || []).find((e) => e.id === editId);
        if (edit) return edit;
      }
    }
    return null;
  }

  function rerenderEditCard(edit) {
    const card = messagesBox.querySelector(`.edit-card[data-edit="${edit.id}"]`);
    if (!card) return;
    const tmp = document.createElement('div');
    tmp.innerHTML = editCard(edit);
    card.replaceWith(tmp.firstElementChild);
  }

  function rendAllEditCards() {
    for (const mode of ['fast', 'deep']) {
      for (const msg of state.messages[mode] || []) {
        for (const edit of (msg.edits || [])) rerenderEditCard(edit);
      }
    }
  }

  async function ensureEditCheckpoint(edit) {
    if (edit.checkpointed) return;
    edit.checkpointed = true;
    if (!state.current || state.current.kind !== 'draft') return;
    try {
      await flushSave();
      await api(`/api/novels/${state.current.id}/checkpoints`, jsonReq('POST', {
        label: `改稿前 · ${truncate(edit.note || editTargetLabel(edit), 40)}`,
        source: 'auto',
      }));
    } catch { /* snapshot is best-effort */ }
  }

  async function applyEditDecision(edit, mutate) {
    const op = edit.op || 'edit';
    const before = op === 'edit'
      ? edit.hunks.map((h) => h.state || 'pending')
      : (edit.state || 'pending');
    mutate();
    const willChange = op === 'edit'
      ? edit.hunks.some((h) => h.state === 'accepted')
      : edit.state === 'accepted';
    const needsApply = op === 'edit' ? (willChange || !!edit.applied) : willChange;
    if (needsApply) {
      if (willChange) await ensureEditCheckpoint(edit);
      if (!(await applyEdit(edit))) {
        if (op === 'edit') edit.hunks.forEach((h, i) => { h.state = before[i]; });
        else edit.state = before;
        return false;
      }
      edit.applied = willChange;
    }
    rerenderEditCard(edit);
    rendAllEditCards();
    if (state.reviewEditId === edit.id) renderReview();
    await refreshFileTree();
    await refreshChapters();
    saveMessages();
    updateAcceptAllButton();
    if (op === 'edit' && String(edit.path || '').startsWith('章节/')
        && edit.hunks.length && edit.hunks.every((h) => h.state)
        && edit.hunks.some((h) => h.state === 'accepted')) {
      toast('已写入正文。点「工具 → 同步记忆」可以更新设定。');
    }
    return true;
  }

  function handleEditClick(btn) {
    const holder = btn.closest('[data-edit]');
    if (!holder) return;
    const edit = findEdit(holder.dataset.edit);
    if (!edit) return;

    const act = btn.dataset.editAct;
    const op = edit.op || 'edit';
    if (act === 'accept-all' || act === 'accept') {
      applyEditDecision(edit, () => {
        if (op === 'edit') edit.hunks.forEach((h) => { h.state = 'accepted'; });
        else edit.state = 'accepted';
      });
      return;
    }
    if (act === 'reject-all' || act === 'reject') {
      applyEditDecision(edit, () => {
        if (op === 'edit') edit.hunks.forEach((h) => { h.state = 'rejected'; });
        else edit.state = 'rejected';
      });
      return;
    }
    if (op !== 'edit') return;

    const hunkEl = btn.closest('[data-hunk]');
    if (!hunkEl) return;
    const hunk = edit.hunks.find((h) => h.id === hunkEl.dataset.hunk);
    if (!hunk) return;
    applyEditDecision(edit, () => {
      if (btn.dataset.hunkAct === 'accept') hunk.state = 'accepted';
      else if (btn.dataset.hunkAct === 'reject') hunk.state = 'rejected';
      else hunk.state = 'pending';
    });
  }

  async function acceptAllSessionEdits() {
    if (state.acceptingAll || state.streaming) return;
    const edits = pendingSessionEdits();
    if (!edits.length) { updateAcceptAllButton(); return; }
    if (!state.current || state.current.kind !== 'draft') {
      toast('改稿只能应用到「我的作品」，参考作品不可编辑', 'error');
      return;
    }
    state.acceptingAll = true;
    updateAcceptAllButton();
    let accepted = 0;
    let failed = 0;
    try {
      await flushSave();
      for (const edit of edits) {
        const op = edit.op || 'edit';
        const ok = await applyEditDecision(edit, () => {
          if (op === 'edit') {
            (edit.hunks || []).forEach((h) => { h.state = 'accepted'; });
          } else {
            edit.state = 'accepted';
          }
        });
        if (ok) accepted += 1;
        else failed += 1;
      }
      if (state.reviewEditId) closeReview();
      await refreshFileTree();
      await refreshChapters();
      if (state.current && state.current.kind === 'draft') {
        const files = state.files || {};
        const paths = ['章节', '构思', '记忆', '追踪'].flatMap((folder) =>
          (files[folder] || []).map((f) => f.path));
        let target = state.currentFile ? state.currentFile.path : '';
        if (!target || !paths.includes(target)) {
          target = ((files['章节'] || [])[0] || (files['构思'] || [])[0] || {}).path || '';
        }
        if (target) {
          await openFile(target, { force: true });
        } else {
          state.currentFile = null;
          editor.value = '';
          updateWordCount();
          renderHero();
          renderFileList();
        }
        updateDocMeta();
      }
      renderMessages();
      saveMessages();
      if (accepted && !failed) toast(`已接受本次会话的 ${accepted} 项修改，已回到编辑状态`);
      else if (accepted) toast(`已接受 ${accepted} 项修改，${failed} 项未能应用，请查看提示`, 'error');
      else if (failed) toast('修改未能应用，请检查文件是否已被改动', 'error');
    } finally {
      state.acceptingAll = false;
      updateAcceptAllButton();
    }
  }

  // ---------------------------------------------------------------- review in manuscript

  function currentReviewEdit() {
    return state.reviewEditId ? findEdit(state.reviewEditId) : null;
  }

  function openReview(edit) {
    if (!state.current || state.current.kind !== 'draft') return;
    state.reviewEditId = edit.id;
    $('#editor-view').hidden = true;
    $('#kb-view').hidden = true;
    $('#review-view').hidden = false;
    renderReview();
    $('#workspace-body').scrollTop = 0;
  }

  function closeReview() {
    state.reviewEditId = null;
    const view = $('#review-view');
    if (view) view.hidden = true;
    if (state.current && state.current.kind === 'draft') {
      $('#editor-view').hidden = false;
    }
  }

  function sliceBefore(doc, start, n) {
    let from = Math.max(0, start - n);
    if (from > 0) {
      const nl = doc.indexOf('\n', from);
      if (nl !== -1 && nl < start) from = nl + 1;
    }
    return doc.slice(from, start);
  }

  function sliceAfter(doc, end, n) {
    let to = Math.min(doc.length, end + n);
    if (to < doc.length) {
      const nl = doc.lastIndexOf('\n', to);
      if (nl > end) to = nl;
    }
    return doc.slice(end, to);
  }

  function plainBlocks(text, cls) {
    if (text === '') return '';
    return text.split('\n').map((p) =>
      `<p class="${cls}">${p.trim() ? escapeHtml(p) : '&nbsp;'}</p>`).join('');
  }

  function reviewHunk(edit, h) {
    const st = h.state || 'pending';
    if (st === 'accepted') {
      return `<div class="rv-hunk plain" data-hunk="${h.id}" data-edit="${edit.id}">` +
        plainBlocks(h.new.join('\n'), 'rv-p') + '</div>';
    }
    if (st === 'rejected') {
      return `<div class="rv-hunk plain" data-hunk="${h.id}" data-edit="${edit.id}">` +
        plainBlocks(h.old.join('\n'), 'rv-p') + '</div>';
    }
    const oldHtml = h.old_count
      ? h.old.map((p) => `<p class="rv-p rv-del">${p.trim() ? escapeHtml(p) : '&nbsp;'}</p>`).join('')
      : '';
    const newHtml = h.new
      .map((p) => `<p class="rv-p rv-ins">${p.trim() ? escapeHtml(p) : '&nbsp;'}</p>`).join('');
    return `<div class="rv-hunk pending" data-hunk="${h.id}" data-edit="${edit.id}">
      <div class="rv-bar">
        <span class="rv-label">${hunkLabel(h)}</span>
        <span class="rv-btns">
          <button class="hunk-btn accept" data-hunk-act="accept">接受</button>
          <button class="hunk-btn reject" data-hunk-act="reject">拒绝</button>
        </span>
      </div>
      <div class="rv-body">${oldHtml}${newHtml}</div>
    </div>`;
  }

  function targetBlocks(edit) {
    const lines = edit.old_text.split('\n');
    const out = [];
    let cursor = 0;
    for (const h of edit.hunks) {
      if (h.old_start > cursor) {
        out.push(plainBlocks(lines.slice(cursor, h.old_start).join('\n'), 'rv-p'));
      }
      out.push(reviewHunk(edit, h));
      cursor = h.old_start + h.old_count;
    }
    if (cursor < lines.length) {
      out.push(plainBlocks(lines.slice(cursor).join('\n'), 'rv-p'));
    }
    return out.join('');
  }

  function renderOpReview(edit) {
    const op = edit.op;
    if (op === 'create') {
      return `<div class="rv-op">
        <div class="rv-op-head">${escapeHtml(edit.path)}` +
        `${edit.new_text ? ` · ${wordCount(edit.new_text)} 字` : ''}</div>
        <pre class="rv-file">${escapeHtml(edit.new_text || '')}</pre>
      </div>`;
    }
    if (op === 'delete') {
      return `<div class="rv-op">
        <div class="rv-op-head">${escapeHtml(edit.path)}</div>
        <pre class="rv-file rv-strike">${escapeHtml(edit.old_text || '')}</pre>
      </div>`;
    }
    return `<div class="rv-op">${(edit.files || []).map((f) =>
      `<div class="rv-op-row"><span>${escapeHtml(f.path)}</span><span>${f.count} 处</span></div>`)
      .join('')}</div>`;
  }

  function renderReview() {
    const edit = currentReviewEdit();
    if (!edit) { closeReview(); return; }

    const op = edit.op || 'edit';
    const acceptBtn = $('#review-accept-all');
    const rejectBtn = $('#review-reject-all');
    if (acceptBtn) {
      acceptBtn.textContent = op === 'edit' ? '全部接受'
        : op === 'create' ? '接受创建'
          : op === 'delete' ? '接受删除' : '接受替换';
    }
    if (rejectBtn) rejectBtn.textContent = op === 'edit' ? '全部放弃' : '忽略';

    $('#review-scope').textContent = editTargetLabel(edit);
    $('#review-count').textContent = editSummary(edit);
    const note = $('#review-note');
    note.hidden = !edit.note;
    note.textContent = edit.note || '';

    if (op !== 'edit') {
      $('#review-paper').innerHTML = renderOpReview(edit);
      return;
    }

    const doc = editor.value;
    let start = Number.isInteger(edit.range_start) ? edit.range_start : 0;
    let end = Number.isInteger(edit.range_end) ? edit.range_end : edit.old_text.length;
    if (Number.isInteger(edit.current_start) && Number.isInteger(edit.current_end)) {
      start = edit.current_start;
      end = edit.current_end;
    }

    const openPath = state.currentFile ? state.currentFile.path : '';
    const sameFile = !edit.path || edit.path === openPath;

    let head = '';
    let tail = '';
    if (sameFile && edit.target !== 'draft') {
      const before = sliceBefore(doc, start, 600);
      const after = sliceAfter(doc, end, 600);
      if (before) {
        head = `<div class="rv-context"><span class="rv-ellipsis">···</span>${plainBlocks(before, 'rv-p')}</div>`;
      }
      if (after) {
        tail = `<div class="rv-context">${plainBlocks(after, 'rv-p')}<span class="rv-ellipsis">···</span></div>`;
      }
    }

    $('#review-paper').innerHTML =
      head + `<div class="rv-target">${targetBlocks(edit)}</div>` + tail;
  }

  function reviewAll(act) {
    const edit = currentReviewEdit();
    if (!edit) return;
    const op = edit.op || 'edit';
    applyEditDecision(edit, () => {
      if (op === 'edit') {
        edit.hunks.forEach((h) => {
          h.state = act === 'accept-all' ? 'accepted' : 'rejected';
        });
      } else {
        edit.state = act === 'accept-all' ? 'accepted' : 'rejected';
      }
    });
  }

  function copyButtonHtml(disabled = false) {
    return `<div class="msg-actions"><button type="button" class="msg-copy" data-copy-msg title="复制全文；先划选文字则复制选区" aria-label="复制消息"${disabled ? ' disabled' : ''}>复制</button></div>`;
  }

  function messageNode(msg, streaming = false) {
    const wrap = document.createElement('div');
    wrap.className = `msg ${msg.role}`;
    wrap._copyText = msg.content || '';
    if (msg.role === 'user') {
      wrap.innerHTML = `<div class="avatar">我</div><div class="bubble"></div>`;
      const bubble = wrap.querySelector('.bubble');
      bubble.textContent = msg.content;
      bubble.insertAdjacentHTML('beforeend', copyButtonHtml(!msg.content));
      return wrap;
    }
    wrap.innerHTML = `<div class="avatar">N</div><div class="bubble">
      <div class="tool-slot"></div>
      <div class="md ${streaming ? 'stream-caret' : ''}">${renderMarkdown(msg.content)}</div>
      ${msg.error ? `<div class="msg-error">${escapeHtml(msg.error)}</div>` : ''}
      <div class="edit-slot">${editsRow(msg)}</div>
      <div class="ref-slot">${refsRow(msg)}</div>
      ${copyButtonHtml(!msg.content)}
    </div>`;
    wrap.querySelector('.tool-slot').innerHTML = toolRow(msg);
    return wrap;
  }

  function refreshAssistantNode(node, msg, streaming) {
    node._copyText = msg.content || '';
    node.querySelector('.tool-slot').innerHTML = toolRow(msg);
    node.querySelector('.ref-slot').innerHTML = refsRow(msg);
    node.querySelector('.edit-slot').innerHTML = editsRow(msg);
    const md = node.querySelector('.md');
    md.innerHTML = renderMarkdown(msg.content);
    md.classList.toggle('stream-caret', !!streaming);
    const copyBtn = node.querySelector('[data-copy-msg]');
    if (copyBtn) copyBtn.disabled = !msg.content;
    const err = node.querySelector('.msg-error');
    if (msg.error) {
      if (err) err.textContent = msg.error;
      else node.querySelector('.bubble').insertAdjacentHTML('beforeend', `<div class="msg-error">${escapeHtml(msg.error)}</div>`);
    }
    updateAcceptAllButton();
  }

  async function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(text);
        return;
      } catch { /* fall back below */ }
    }
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    area.style.pointerEvents = 'none';
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    area.remove();
    if (!ok) throw new Error('copy failed');
  }

  async function handleCopyMessage(btn) {
    const msgNode = btn.closest('.msg');
    if (!msgNode) return;
    let text = msgNode._copyText || '';
    let selected = false;
    const sel = window.getSelection();
    if (sel && !sel.isCollapsed && sel.rangeCount) {
      const range = sel.getRangeAt(0);
      const bubble = msgNode.querySelector('.bubble');
      if (bubble && bubble.contains(range.commonAncestorContainer)) {
        const picked = sel.toString();
        if (picked.trim()) {
          text = picked;
          selected = true;
        }
      }
    }
    if (!text.trim()) return;
    try {
      await copyText(text);
      btn.textContent = '已复制';
      btn.classList.add('copied');
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => {
        btn.textContent = '复制';
        btn.classList.remove('copied');
      }, 1600);
      toast(selected ? '已复制选中文字' : '已复制全文');
    } catch {
      toast('复制失败，请手动按 Ctrl+C / ⌘C', 'error');
    }
  }

  messagesBox.addEventListener('mousedown', (e) => {
    if (e.target.closest('[data-copy-msg]')) e.preventDefault();
  });

  messagesBox.addEventListener('click', (e) => {
    const copyBtn = e.target.closest('[data-copy-msg]');
    if (copyBtn) { handleCopyMessage(copyBtn); return; }
    const editBtn = e.target.closest('[data-hunk-act], [data-edit-act]');
    if (editBtn) { handleEditClick(editBtn); return; }
    const chip = e.target.closest('[data-beat]');
    if (chip) openBeatModal(chip.dataset.beat);
  });

  function scrollChatToBottom(force = false) {
    const gap = chatScroll.scrollHeight - chatScroll.scrollTop - chatScroll.clientHeight;
    if (force || gap < 160) scrollChatToBottom._pending = true;
    if (scrollChatToBottom._pending) {
      requestAnimationFrame(() => {
        chatScroll.scrollTop = chatScroll.scrollHeight;
        scrollChatToBottom._pending = false;
      });
    }
  }

  function autoGrowChat() {
    chatInput.style.height = 'auto';
    chatInput.style.height = Math.min(chatInput.scrollHeight, 132) + 'px';
  }

  chatInput.addEventListener('input', () => {
    autoGrowChat();
    maybeShowMentions();
  });

  chatInput.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const panel = $('#mention-panel');
    if (panel && !panel.hidden) {
      const items = [...panel.querySelectorAll('[data-mention-type]')];
      if (e.key === 'Escape') {
        panel.hidden = true;
        e.preventDefault();
        return;
      }
      if (items.length && (e.key === 'Enter' || e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
        e.preventDefault();
        if (e.key === 'Enter') {
          items[state.mentionIdx || 0].dispatchEvent(
            new MouseEvent('mousedown', { bubbles: true }),
          );
          return;
        }
        const step = e.key === 'ArrowDown' ? 1 : -1;
        state.mentionIdx = ((state.mentionIdx || 0) + step + items.length) % items.length;
        items.forEach((el, i) => el.classList.toggle('active', i === state.mentionIdx));
        return;
      }
    }
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendChat();
    }
  });

  $('#send').addEventListener('click', sendChat);

  $('#suggestions').addEventListener('click', (e) => {
    const btn = e.target.closest('button');
    if (!btn) return;
    chatInput.value = btn.dataset.prompt || btn.textContent;
    autoGrowChat();
    sendChat();
  });

  // ---------------------------------------------------------------- kb scope

  function kbScopeTitles() {
    const byId = new Map(state.kbs.map((n) => [n.id, n]));
    return state.kbNovelIds.map((id) => byId.get(id)).filter(Boolean);
  }

  function renderKbScopeChips() {
    const box = $('#kb-scope-chips');
    if (!box) return;
    const picked = kbScopeTitles();
    box.innerHTML = picked.map((n) =>
      `<span class="ctx-chip kb-scope-chip">参考·${escapeHtml(truncate(n.title, 12))}` +
      `<button data-kb-scope-remove="${n.id}" title="移出参考范围">×</button></span>`).join('');
    const btn = $('#kb-scope-toggle');
    if (btn) {
      btn.classList.toggle('has', picked.length > 0);
      btn.textContent = picked.length ? `参考书目 (${picked.length})` : '＋ 参考书目';
    }
    const desc = $('#mode-desc');
    if (desc && state.mode === 'deep') {
      desc.textContent = picked.length
        ? `深度对话：仅从所选 ${picked.length} 部参考作品中检索。`
        : '深度对话：可检索爽点知识库，引用真实作品结构。';
    }
  }

  function renderKbScopeList() {
    const list = $('#kb-scope-list');
    if (!list) return;
    if (!state.kbs.length) {
      list.innerHTML = '<div class="ctx-empty">知识库还是空的。先在左侧「知识库」导入参考作品并拆书。</div>';
      return;
    }
    const picked = new Set(state.kbNovelIds);
    list.innerHTML = state.kbs.map((n) => {
      const on = picked.has(n.id);
      const meta = `${n.beats || 0} 张桥段卡`;
      return `<label class="ctx-item ${on ? 'on' : ''}">
        <input type="checkbox" data-kb-novel="${n.id}" ${on ? 'checked' : ''} />
        <span class="ci-title">${escapeHtml(n.title)}</span>
        <span class="ci-meta">${meta}</span>
      </label>`;
    }).join('');
  }

  function syncKbScope() {
    store.set('nb.kbNovelIds', state.kbNovelIds);
    renderKbScopeList();
    renderKbScopeChips();
  }

  function toggleKbScopePanel(open) {
    const panel = $('#kb-scope-panel');
    if (!panel) return;
    if (open === undefined) panel.hidden = !panel.hidden;
    else panel.hidden = !open;
    if (!panel.hidden) renderKbScopeList();
  }

  document.addEventListener('click', (e) => {
    const toggle = e.target.closest('#kb-scope-toggle');
    if (toggle) {
      e.stopPropagation();
      toggleKbScopePanel();
      return;
    }
    const btn = e.target.closest('[data-kb-scope-remove]');
    if (btn) {
      state.kbNovelIds = state.kbNovelIds.filter((id) => id !== btn.dataset.kbScopeRemove);
      syncKbScope();
    }
  });

  document.addEventListener('change', (e) => {
    const input = e.target.closest('[data-kb-novel]');
    if (!input) return;
    const id = input.dataset.kbNovel;
    if (input.checked) {
      if (!state.kbNovelIds.includes(id)) state.kbNovelIds.push(id);
    } else {
      state.kbNovelIds = state.kbNovelIds.filter((x) => x !== id);
    }
    syncKbScope();
  });

  // ---------------------------------------------------------------- chapter context

  async function refreshChapters() {
    state.chapterCache = [];
    if (!state.current || state.current.kind !== 'draft') {
      renderCtxChips();
      return;
    }
    state.chapterCache = (state.files?.['章节'] || []).map((f, index) => ({
      index,
      title: f.title,
      word_count: f.word_count || 0,
      path: f.path,
    }));
    state.contextChapters = state.contextChapters.filter(
      (i) => i >= 0 && i < state.chapterCache.length);
    renderCtxChips();
  }

  function renderCtxChips() {
    const box = $('#ctx-chips');
    if (!box) return;
    const picked = state.contextChapters
      .map((i) => state.chapterCache[i]).filter(Boolean);
    box.innerHTML = picked.map((ch) =>
      `<span class="ctx-chip" title="作为上下文；改稿时作为定向修改目标">${escapeHtml(truncate(ch.title, 14))}` +
      `<button data-ctx-remove="${ch.index}" title="移出上下文">×</button></span>`).join('');
    $('#ctx-toggle').classList.toggle('has', picked.length > 0);
  }

  function renderCtxList() {
    const list = $('#ctx-list');
    if (!state.chapterCache.length) {
      list.innerHTML = '<div class="ctx-empty">这本书还没有章节。先写正文，或让我新增一章后再选。</div>';
      return;
    }
    list.innerHTML = state.chapterCache.map((ch) => {
      const on = state.contextChapters.includes(ch.index);
      return `<label class="ctx-item ${on ? 'on' : ''}">
        <input type="checkbox" data-chapter="${ch.index}" ${on ? 'checked' : ''} />
        <span class="ci-title">${escapeHtml(ch.title)}</span>
        <span class="ci-meta">${ch.word_count} 字</span>
      </label>`;
    }).join('');
  }

  $('#ctx-toggle').addEventListener('click', async (e) => {
    e.stopPropagation();
    const panel = $('#ctx-panel');
    if (!panel.hidden) { panel.hidden = true; return; }
    if (!state.current || state.current.kind !== 'draft') {
      toast('选择或新建一部作品后再加入上下文', 'error');
      return;
    }
    await flushSave();
    await refreshChapters();
    renderCtxList();
    panel.hidden = false;
  });

  $('#ctx-done').addEventListener('click', () => { $('#ctx-panel').hidden = true; });

  const kbScopeDone = $('#kb-scope-done');
  if (kbScopeDone) kbScopeDone.addEventListener('click', () => { $('#kb-scope-panel').hidden = true; });
  const kbScopeClear = $('#kb-scope-clear');
  if (kbScopeClear) kbScopeClear.addEventListener('click', () => {
    state.kbNovelIds = [];
    syncKbScope();
  });
  const kbScopeAll = $('#kb-scope-all');
  if (kbScopeAll) kbScopeAll.addEventListener('click', () => {
    state.kbNovelIds = state.kbs.map((n) => n.id);
    syncKbScope();
  });

  $('#ctx-clear').addEventListener('click', () => {
    state.contextChapters = [];
    renderCtxList();
    renderCtxChips();
  });

  $('#ctx-refresh').addEventListener('click', async () => {
    await flushSave();
    await refreshChapters();
    renderCtxList();
  });

  $('#ctx-list').addEventListener('change', (e) => {
    const input = e.target.closest('[data-chapter]');
    if (!input) return;
    const idx = Number(input.dataset.chapter);
    if (input.checked) {
      if (state.contextChapters.length >= 5) {
        input.checked = false;
        toast('最多同时加入 5 章上下文/定向修改目标', 'error');
        return;
      }
      if (!state.contextChapters.includes(idx)) state.contextChapters.push(idx);
    } else {
      state.contextChapters = state.contextChapters.filter((i) => i !== idx);
    }
    renderCtxList();
    renderCtxChips();
  });

  $('#ctx-chips').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ctx-remove]');
    if (!btn) return;
    state.contextChapters = state.contextChapters.filter(
      (i) => i !== Number(btn.dataset.ctxRemove));
    renderCtxChips();
    if (!$('#ctx-panel').hidden) renderCtxList();
  });

  document.addEventListener('click', (e) => {
    const panel = $('#ctx-panel');
    if (panel && !panel.hidden) {
      if (!e.target.closest('#ctx-panel') && !e.target.closest('#ctx-toggle')) {
        panel.hidden = true;
      }
    }
    const kbPanel = $('#kb-scope-panel');
    if (kbPanel && !kbPanel.hidden
        && !e.target.closest('#kb-scope-panel') && !e.target.closest('#kb-scope-toggle')) {
      kbPanel.hidden = true;
    }
    const mention = $('#mention-panel');
    if (mention && !mention.hidden
        && !e.target.closest('#mention-panel') && !e.target.closest('#chat-input')) {
      mention.hidden = true;
    }
    const menu = $('#tools-menu');
    if (menu && !menu.hidden && !e.target.closest('.tools-wrap')) {
      menu.hidden = true;
    }
  });

  // ---------------------------------------------------------------- @ mentions

  function mentionKey(m) {
    return m.type === 'chapter' ? `chapter:${m.index}` : `beat:${m.id}`;
  }

  function renderMentionChips() {
    const box = $('#mention-chips');
    if (!box) return;
    box.innerHTML = state.mentions.map((m) => {
      const label = m.type === 'chapter' ? m.title : `卡片·${m.title}`;
      return `<span class="ctx-chip mention">@${escapeHtml(truncate(label, 14))}` +
        `<button data-mention-remove="${mentionKey(m)}" title="移出上下文">×</button></span>`;
    }).join('');
  }

  function currentMentionQuery() {
    const pos = chatInput.selectionStart;
    if (pos == null) return null;
    const before = chatInput.value.slice(0, pos);
    const m = before.match(/(^|[\s（(])@([^\s@]{0,20})$/);
    if (!m) return null;
    const query = m[2];
    return { query, start: pos - query.length - 1, end: pos };
  }

  function renderMentionPanel(query) {
    const chapterBox = $('#mention-chapters');
    const beatBox = $('#mention-beats');
    const empty = $('#mention-empty');
    if (!chapterBox || !beatBox) return;

    const chapters = state.chapterCache
      .filter((c) => !query || c.title.includes(query))
      .slice(0, 5);
    chapterBox.innerHTML = chapters.map((c) =>
      `<button class="mention-item" data-mention-type="chapter" data-index="${c.index}" data-title="${escapeHtml(c.title)}">
        <span class="mi-title">${escapeHtml(c.title)}</span>
        <span class="mi-meta">章节 · ${c.word_count} 字</span>
      </button>`).join('');

    const beats = (state.mentionBeats || []).slice(0, 5);
    beatBox.innerHTML = beats.map((b) =>
      `<button class="mention-item" data-mention-type="beat" data-id="${b.id}" data-title="${escapeHtml(b.title)}">
        <span class="mi-title">${escapeHtml(b.title)}</span>
        <span class="mi-meta">${escapeHtml(b.kind_name || '卡片')}</span>
      </button>`).join('');

    if (empty) empty.hidden = !!(chapterBox.innerHTML || beatBox.innerHTML);
  }

  const fetchMentionBeats = debounce(async (query) => {
    if (!query) {
      state.mentionBeats = [];
      renderMentionPanel(query);
      return;
    }
    try {
      const res = await api(`/api/beats?limit=5&precision=2&kind=&q=${encodeURIComponent(query)}`);
      state.mentionBeats = res.results || [];
    } catch {
      state.mentionBeats = [];
    }
    renderMentionPanel(query);
  }, 200);

  function maybeShowMentions() {
    const panel = $('#mention-panel');
    if (!panel) return;
    const q = currentMentionQuery();
    if (!q) { panel.hidden = true; return; }
    panel.hidden = false;
    state.mentionIdx = 0;
    if (!state.chapterCache.length && state.current && state.current.kind === 'draft') {
      refreshChapters().then(() => renderMentionPanel(q.query));
    }
    renderMentionPanel(q.query);
    fetchMentionBeats(q.query);
  }

  function insertMention(item) {
    const q = currentMentionQuery();
    if (!q) return;
    const token = `@${item.title} `;
    chatInput.value = chatInput.value.slice(0, q.start) + token + chatInput.value.slice(q.end);
    const caret = q.start + token.length;
    chatInput.setSelectionRange(caret, caret);
    if (!state.mentions.some((m) => mentionKey(m) === mentionKey(item))) {
      state.mentions.push(item);
    }
    renderMentionChips();
    $('#mention-panel').hidden = true;
    chatInput.focus();
    autoGrowChat();
  }

  $('#mention-panel').addEventListener('mousedown', (e) => {
    const btn = e.target.closest('[data-mention-type]');
    if (!btn) return;
    e.preventDefault();
    const type = btn.dataset.mentionType;
    insertMention({
      type,
      index: type === 'chapter' ? Number(btn.dataset.index) : undefined,
      id: type === 'beat' ? btn.dataset.id : undefined,
      title: btn.dataset.title || btn.textContent.trim(),
    });
  });

  $('#mention-chips').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-mention-remove]');
    if (!btn) return;
    const key = btn.dataset.mentionRemove;
    state.mentions = state.mentions.filter((m) => mentionKey(m) !== key);
    renderMentionChips();
  });

  // ---------------------------------------------------------------- review wiring

  $('#review-accept-all').addEventListener('click', () => reviewAll('accept-all'));
  $('#review-reject-all').addEventListener('click', () => reviewAll('reject-all'));
  $('#review-close').addEventListener('click', closeReview);

  $('#review-view').addEventListener('click', (e) => {
    const btn = e.target.closest('[data-hunk-act]');
    if (btn) handleEditClick(btn);
  });

  function switchMode(mode) {
    if (state.streaming || mode === state.mode) return;
    state.mode = mode;
    store.set('nb.mode', mode);
    if (!state.sessions[mode]) {
      state.sessions[mode] = newSessionId();
      saveSessionsForNovel();
    }
    state.session = state.sessions[mode];
    saveSessionsForNovel();
    state.messages = { fast: [], deep: [] };
    closeReview();
    applyModeUi();
    loadMessages();
  }

  $$('#mode-switch button').forEach((btn) => {
    btn.addEventListener('click', () => switchMode(btn.dataset.mode));
  });

  $('#chat-new').addEventListener('click', startNewSession);
  $('#chat-history').addEventListener('click', async () => {
    const panel = $('#session-panel');
    if (panel && !panel.hidden) { closeSessionPanel(); return; }
    await openSessionPanel();
  });
  $('#session-close').addEventListener('click', closeSessionPanel);
  $('#session-refresh').addEventListener('click', loadSessionList);
  $('#session-list').addEventListener('click', (e) => {
    const item = e.target.closest('[data-session-id]');
    if (item) openSession(item.dataset.sessionId, item.dataset.sessionMode);
  });
  $('#chat-accept-all').addEventListener('click', acceptAllSessionEdits);

  function currentSelection() {
    if (!state.current || state.current.kind !== 'draft') return '';
    const start = editor.selectionStart;
    const end = editor.selectionEnd;
    if (start === end) return '';
    return editor.value.slice(start, end);
  }

  function updateContextChip() {
    const sel = currentSelection();
    state.selection = sel;
    const chip = $('#context-chip');
    if (sel.trim()) {
      chip.hidden = false;
      chip.textContent = `已选中 ${wordCount(sel)} 字，将随问题一起发送`;
    } else {
      chip.hidden = true;
    }
  }

  async function sendChat() {
    const text = chatInput.value.trim();
    if (!text || state.streaming) return;
    if (!state.current) { toast('先选择或新建一部作品', 'error'); return; }
    await flushSave();

    const selection = currentSelection();
    const selStart = selection ? editor.selectionStart : null;
    const selEnd = selection ? editor.selectionEnd : null;
    const draft = state.current.kind === 'draft' ? editor.value : '';
    const mentions = state.mentions.slice();
    const history = state.messages[state.mode].slice(-12).map((m) => ({
      role: m.role, content: m.content,
    }));

    const userMsg = { role: 'user', content: text };
    const assistantMsg = { role: 'assistant', content: '', tools: [], refs: [], edits: [] };
    state.messages[state.mode].push(userMsg, assistantMsg);
    messagesBox.appendChild(messageNode(userMsg));
    const node = messageNode(assistantMsg, true);
    messagesBox.appendChild(node);
    renderChatEmpty();
    saveMessages();
    scrollChatToBottom(true);

    chatInput.value = '';
    autoGrowChat();
    state.mentions = [];
    renderMentionChips();
    $('#mention-panel').hidden = true;
    state.streaming = true;
    $('#send').disabled = true;

    let pendingFrame = null;
    const scheduleRender = () => {
      if (pendingFrame) return;
      pendingFrame = requestAnimationFrame(() => {
        pendingFrame = null;
        refreshAssistantNode(node, assistantMsg, true);
        scrollChatToBottom();
      });
    };

    try {
      const res = await fetch('/api/chat', jsonReq('POST', {
        mode: state.mode,
        message: text,
        history,
        novel_id: state.current.id,
        draft,
        path: state.currentFile ? state.currentFile.path : null,
        file_text: state.current.kind === 'draft' ? editor.value : null,
        selection,
        selection_start: selStart,
        selection_end: selEnd,
        context_chapters: state.contextChapters.slice(),
        kb_novel_ids: state.mode === 'deep' ? state.kbNovelIds.slice() : [],
        mentions,
        session_id: state.session,
      }));
      if (!res.ok || !res.body) throw new Error(`对话请求失败 (${res.status})`);

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buffer.indexOf('\n\n')) >= 0) {
          const chunk = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue;
            let ev;
            try { ev = JSON.parse(line.slice(5).trim()); } catch { continue; }

            if (ev.type === 'delta') {
              assistantMsg.content += ev.text || '';
              scheduleRender();
            } else if (ev.type === 'tool') {
              if (ev.state === 'start') {
                assistantMsg.tools.push({ name: ev.name, done: false });
              } else {
                const running = [...assistantMsg.tools].reverse().find((t) => !t.done);
                if (running) running.done = true;
              }
              scheduleRender();
            } else if (ev.type === 'refs') {
              assistantMsg.refs = ev.refs || [];
              scheduleRender();
            } else if (ev.type === 'edit') {
              if (ev.edit) {
                assistantMsg.edits.push(ev.edit);
                scheduleRender();
                openReview(ev.edit);
              }
            } else if (ev.type === 'notice') {
              assistantMsg.content += `\n\n> ${ev.text}`;
              scheduleRender();
            } else if (ev.type === 'error') {
              assistantMsg.error = ev.text || '生成失败';
              scheduleRender();
            }
          }
        }
      }
    } catch (err) {
      assistantMsg.error = err.message;
    } finally {
      assistantMsg.tools.forEach((t) => { t.done = true; });
      state.streaming = false;
      $('#send').disabled = false;
      refreshAssistantNode(node, assistantMsg, false);
      saveMessages();
      updateAcceptAllButton();
      const sessionPanel = $('#session-panel');
      if (sessionPanel && !sessionPanel.hidden) loadSessionList();
      scrollChatToBottom();
    }
  }

  // ---------------------------------------------------------------- book tools

  function checkpointListHtml(items) {
    if (!items.length) return '<div class="empty-note">还没有历史版本。改稿前会自动存一版。</div>';
    return items.map((cp) => {
      const when = String(cp.created_at || '').replace('T', ' ').slice(0, 16);
      const src = cp.source === 'auto' ? '自动' : '手动';
      return `<div class="cp-item">
        <div class="cp-main">
          <div class="cp-label">${escapeHtml(cp.label || '未命名版本')}
            <span class="cp-src ${cp.source === 'auto' ? 'auto' : ''}">${src}</span></div>
          <div class="cp-meta">${when} · ${cp.word_count || 0} 字</div>
        </div>
        <div class="cp-actions">
          <button class="line-btn" data-cp-restore="${cp.id}">恢复</button>
          <button class="ghost-btn" data-cp-del="${cp.id}">删除</button>
        </div>
      </div>`;
    }).join('');
  }

  async function openHistory() {
    if (!state.current || state.current.kind !== 'draft') return;
    await flushSave();
    const items = await api(`/api/novels/${state.current.id}/checkpoints`).catch(() => []);
    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <h3>版本历史</h3>
          <p>agent 改稿前会自动存一版；恢复时也会先存一份当前稿。</p>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="cp-create">
          <input id="cp-label" type="text" placeholder="给当前版本起个名字（可选）" />
          <button class="line-btn" id="cp-save">保存当前版本</button>
        </div>
        <div class="cp-list" id="cp-list">${checkpointListHtml(items)}</div>
      </div>
      <div class="modal-foot"><button class="ghost-btn" data-close>关闭</button></div>
    `);

    const root = $('#modal-root');
    root.querySelector('#cp-save').addEventListener('click', async () => {
      const label = root.querySelector('#cp-label').value.trim();
      try {
        await api(`/api/novels/${state.current.id}/checkpoints`, jsonReq('POST', { label }));
        await openHistory();
        toast('已保存当前版本');
      } catch (err) { toast(err.message, 'error'); }
    });
    root.querySelector('#cp-list').addEventListener('click', async (e) => {
      const restore = e.target.closest('[data-cp-restore]');
      const del = e.target.closest('[data-cp-del]');
      if (restore) {
        try {
          const res = await api(
            `/api/novels/${state.current.id}/checkpoints/${restore.dataset.cpRestore}/restore`,
            { method: 'POST' },
          );
          closeModal();
          if (state.reviewEditId) closeReview();
          state.currentFile = null;
          editor.value = '';
          await loadWorkspace(state.current);
          refreshNovels();
          toast('已恢复到该版本，回滚前的稿子已自动存档');
        } catch (err) { toast(err.message, 'error'); }
      }
      if (del) {
        try {
          await api(`/api/novels/${state.current.id}/checkpoints/${del.dataset.cpDel}`,
            { method: 'DELETE' });
          await openHistory();
        } catch (err) { toast(err.message, 'error'); }
      }
    });
  }

  const DEFAULT_RULES = `文风：冷峻、短句优先，少用形容词堆砌。
称谓：主角统一称「林砚」，不写「林砚公子」。
禁用词：邪魅一笑、嘴角勾起
世界观：灵气复苏，没有修仙门派。`;

  async function openRules() {
    if (!state.current || state.current.kind !== 'draft') return;
    let rules = '';
    try {
      rules = (await api(`/api/novels/${state.current.id}/rules`)).rules || '';
    } catch { /* ignore */ }
    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <h3>本书规则</h3>
          <p>每次对话自动带进上下文；agent 改稿和一致性检查都会遵守。</p>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="field">
          <label>规则（纯文本，一行一条）</label>
          <textarea id="rules-text" class="rules-text">${escapeHtml(rules || DEFAULT_RULES)}</textarea>
        </div>
        <div class="rules-tip">写「禁用词：A、B」会被「一致性检查」识别并在正文里标出。</div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn" id="rules-save">保存</button>
      </div>
    `);
    $('#rules-save').addEventListener('click', async () => {
      try {
        await api(`/api/novels/${state.current.id}/rules`,
          jsonReq('PUT', { rules: $('#rules-text').value }));
        closeModal();
        toast('本书规则已保存');
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  async function openBatchReplace() {
    if (!state.current || state.current.kind !== 'draft') return;
    await flushSave();
    await refreshChapters();
    const boxes = state.chapterCache.length
      ? state.chapterCache.map((ch) => `<label class="ctx-item">
          <input type="checkbox" data-batch-ch="${ch.index}" />
          <span class="ci-title">${escapeHtml(ch.title)}</span>
          <span class="ci-meta">${ch.word_count} 字</span>
        </label>`).join('')
      : '<div class="ctx-empty">这本书还没有章节。</div>';
    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <h3>批量替换</h3>
          <p>改名、统一称谓、删口头禅。先生成逐段差异，确认后才写入正文。</p>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="field-row">
          <div class="field"><label>查找</label><input id="batch-find" type="text" placeholder="林砚" /></div>
          <div class="field"><label>替换为（留空即删除）</label><input id="batch-replace-text" type="text" placeholder="沈砚" /></div>
        </div>
        <div class="field">
          <label>范围（不勾选 = 全书）</label>
          <div class="batch-chapters">${boxes}</div>
        </div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn" id="batch-preview">预览改动</button>
      </div>
    `, { wide: true });

    const root = $('#modal-root');
    root.querySelector('#batch-preview').addEventListener('click', async () => {
      const find = root.querySelector('#batch-find').value;
      const replace = root.querySelector('#batch-replace-text').value;
      const chapters = [...root.querySelectorAll('[data-batch-ch]:checked')]
        .map((el) => Number(el.dataset.batchCh));
      if (!find) { toast('请先填写要查找的内容', 'error'); return; }
      try {
        const res = await api(`/api/novels/${state.current.id}/batch-replace`, jsonReq('POST', {
          find, replace, chapters,
        }));
        if (!res.edit) { toast('没有找到匹配内容', 'error'); return; }
        closeModal();
        injectEditMessage(
          res.edit,
          `**批量替换**：${find} → ${replace || '（删除）'}，共 ${res.count} 处。请在正文里逐段确认。`,
        );
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  function injectEditMessage(edit, intro) {
    const msg = { role: 'assistant', content: intro, tools: [], refs: [], edits: [edit] };
    state.messages[state.mode].push(msg);
    messagesBox.appendChild(messageNode(msg));
    saveMessages();
    renderChatEmpty();
    scrollChatToBottom(true);
    openReview(edit);
  }

  function jumpTo(position, len = 0) {
    closeModal();
    if (state.reviewEditId) closeReview();
    const body = $('#workspace-body');
    editor.focus();
    editor.setSelectionRange(position, position + Math.max(1, len));
    const total = editor.value.length || 1;
    const ratio = Math.max(0, Math.min(1, position / total));
    body.scrollTop = ratio * Math.max(0, editor.scrollHeight - body.clientHeight);
  }

  async function openSearch() {
    if (!state.current || state.current.kind !== 'draft') return;
    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>全书检索</h3><p>按当前正文搜索，点结果跳到对应位置。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="kb-search">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.7">
            <circle cx="11" cy="11" r="6.5" /><path d="m16 16 4 4" />
          </svg>
          <input id="book-q" placeholder="人名、物品、台词…" />
        </div>
        <div class="search-meta" id="book-meta"></div>
        <div class="search-list" id="book-results"></div>
      </div>
      <div class="modal-foot"><button class="ghost-btn" data-close>关闭</button></div>
    `, { wide: true });

    const input = $('#book-q');
    const results = $('#book-results');
    const meta = $('#book-meta');
    input.focus();

    const run = debounce(async () => {
      const q = input.value.trim();
      if (!q) { results.innerHTML = ''; meta.textContent = ''; return; }
      try {
        const res = await api(`/api/novels/${state.current.id}/search`,
          jsonReq('POST', { q }));
        meta.textContent = `命中 ${res.results.length} 处`;
        results.innerHTML = res.results.length
          ? res.results.map((r) => `<button class="search-item" data-path="${escapeHtml(r.path || '')}" data-pos="${r.position}" data-len="${q.length}">
              <span class="si-chapter">${escapeHtml(r.chapter_title)}</span>
              <span class="si-snippet">${escapeHtml(r.snippet)}</span>
            </button>`).join('')
          : '<div class="empty-note">没有命中。</div>';
      } catch (err) { meta.textContent = err.message; }
    }, 220);

    input.addEventListener('input', run);
    results.addEventListener('click', (e) => {
      const item = e.target.closest('[data-pos]');
      if (!item) return;
      jumpToResult(item.dataset.path || '', Number(item.dataset.pos), Number(item.dataset.len) || 0);
    });
  }

  async function openStoryState() {
    if (!state.current || state.current.kind !== 'draft') return;
    await flushSave();
    let data;
    try {
      data = await api(`/api/novels/${state.current.id}/story-state`);
    } catch (err) { toast(err.message, 'error'); return; }
    const g = data.guard || {};
    const label = { ok: '通过', warn: '有提醒', block: '阻断' }[g.status] || g.status || '未知';
    const listHtml = (items) => (items && items.length)
      ? `<ul class="story-issues">${items.map((x) => `<li>${escapeHtml(x)}</li>`).join('')}</ul>`
      : '<p class="muted">无</p>';
    const active = (data.active_foreshadow || []).map((f) =>
      `<li>${escapeHtml(f.id || '')} ${escapeHtml(f.summary || '')}（${escapeHtml(f.status || '')}）</li>`).join('');
    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>写作工程</h3><p>写前守卫 · 追踪状态卡 · 双时间线（作者真相 / 读者已知）</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="story-guard status-${escapeHtml(g.status || 'ok')}">
          <strong>写前检查：目标第${escapeHtml(g.chapter || '?')}章 · ${escapeHtml(label)}</strong>
        </div>
        <div class="story-block"><h4>阻断项</h4>${listHtml(g.blocking)}</div>
        <div class="story-block"><h4>提醒</h4>${listHtml(g.warnings)}</div>
        <div class="story-block"><h4>建议</h4>${listHtml(g.suggestions)}</div>
        <div class="story-block"><h4>活跃伏笔</h4>${active ? `<ul class="story-issues">${active}</ul>` : '<p class="muted">无</p>'}</div>
        <div class="story-block"><h4>续写状态卡（追踪/上下文.md）</h4>
          <pre class="story-card">${escapeHtml(g.status_card || '（尚无追踪状态）')}</pre>
        </div>
        <p class="muted" style="font-size:11px">追踪文件在左侧「作品文件 → 追踪」；更新追踪请让 agent 调用 update_story_tracking，不要手改自动生成的派生文件。</p>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" id="story-refresh">刷新</button>
        <button class="primary-btn" data-close>知道了</button>
      </div>
    `, { wide: true });
    const btn = $('#story-refresh');
    if (btn) btn.addEventListener('click', openStoryState);
  }

  async function openLint() {
    if (!state.current || state.current.kind !== 'draft') return;
    await runLintModal();
  }

  async function syncMemory() {
    if (!state.current || state.current.kind !== 'draft') return;
    if (state.streaming) { toast('等当前回复结束再同步', 'error'); return; }
    await flushSave();
    const file = state.currentFile ? state.currentFile.path : '刚改完的章节';
    chatInput.value = `刚改完 ${file}。请按「连续性维护」检查并更新 记忆/ 中相关的文件（人物状态、时间线、伏笔、道具、关系）；没有变化就明确说「记忆无需更新」。`;
    autoGrowChat();
    chatInput.focus();
    await sendChat();
  }

  async function runLintModal() {
    let issues = [];
    try {
      const res = await api(`/api/novels/${state.current.id}/lint`,
        jsonReq('POST', {}));
      issues = res.issues || [];
    } catch (err) { toast(err.message, 'error'); return; }

    const rows = issues.length
      ? issues.map((it) => `<button class="lint-item ${it.level}" data-path="${escapeHtml(it.path || '')}" data-pos="${it.file_position != null ? it.file_position : it.position}" data-len="10">
          <span class="li-title">${escapeHtml(it.title)}</span>
          <span class="li-meta">${escapeHtml(it.chapter)}</span>
          <span class="li-advice">${escapeHtml(it.advice)}</span>
        </button>`).join('')
      : '<div class="empty-note">没有发现机械性问题。</div>';

    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>一致性检查</h3><p>章节序号、标题格式、标点混用、超长段落、本书禁用词。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body"><div class="lint-list">${rows}</div></div>
      <div class="modal-foot">
        <button class="ghost-btn" id="lint-rerun">重新检查</button>
        <button class="primary-btn" data-close>知道了</button>
      </div>
    `, { wide: true });

    $('#lint-rerun').addEventListener('click', runLintModal);
    $('#modal-root .lint-list').addEventListener('click', (e) => {
      const item = e.target.closest('[data-pos]');
      if (!item) return;
      jumpToResult(item.dataset.path || '', Number(item.dataset.pos), Number(item.dataset.len) || 0);
    });
  }

  // ---------------------------------------------------------------- import

  function openImportModal() {
    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <h3>导入参考作品</h3>
          <p>支持多选 txt / md 或整个文件夹。每个文件会成为一部独立参考作品，自动切章、抽爽点。</p>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <div class="drop-zone" id="drop-zone">
          <div class="drop-title"><strong>拖拽文件或文件夹到这里</strong></div>
          <div class="drop-actions">
            <button class="line-btn" id="pick-files" type="button">选择文件</button>
            <button class="line-btn" id="pick-dir" type="button">选择文件夹</button>
          </div>
          <div class="drop-hint">支持 .txt / .md，单个文件至少 200 字；文件夹会递归读取</div>
          <input type="file" id="imp-files" accept=".txt,.md,text/plain" multiple hidden />
          <input type="file" id="imp-dir" webkitdirectory directory multiple hidden />
        </div>
        <div class="picked-list" id="picked-list"></div>
        <div class="field-row" style="margin-top:14px">
          <div class="field"><label>题材（应用到本批）</label><input id="imp-genre" type="text" placeholder="玄幻 / 都市 / 仙侠 / 悬疑…" /></div>
          <div class="field"><label>作者（可选）</label><input id="imp-author" type="text" placeholder="统一署名" /></div>
        </div>
        <div class="field"><label>或者粘贴一本的正文（至少 200 字）</label><textarea id="imp-text" placeholder="粘贴正文；如果已选择文件，则忽略这里"></textarea></div>
        <label class="switch-row"><input type="checkbox" id="imp-llm" checked /> 使用大模型精炼（未配置模型时自动回退到规则引擎）</label>
        <div class="progress-wrap" id="progress-wrap" hidden>
          <div class="progress-bar"><i id="progress-fill"></i></div>
          <div class="progress-text"><span id="progress-msg">准备中</span><span id="progress-pct">0%</span></div>
        </div>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn" id="imp-go">开始拆书</button>
      </div>
    `, { wide: true });

    const root = $('#modal-root');
    let picked = [];

    const drop = root.querySelector('#drop-zone');
    const filesInput = root.querySelector('#imp-files');
    const dirInput = root.querySelector('#imp-dir');
    const listBox = root.querySelector('#picked-list');
    const goBtn = root.querySelector('#imp-go');

    root.querySelector('#pick-files').addEventListener('click', (e) => {
      e.stopPropagation();
      filesInput.click();
    });
    root.querySelector('#pick-dir').addEventListener('click', (e) => {
      e.stopPropagation();
      dirInput.click();
    });
    drop.addEventListener('click', (e) => {
      if (e.target.closest('button')) return;
      filesInput.click();
    });

    filesInput.addEventListener('change', () => addFiles([...filesInput.files]));
    dirInput.addEventListener('change', () => addFiles([...dirInput.files]));

    drop.addEventListener('dragover', (e) => {
      e.preventDefault();
      drop.classList.add('over');
    });
    drop.addEventListener('dragleave', () => drop.classList.remove('over'));
    drop.addEventListener('drop', async (e) => {
      e.preventDefault();
      drop.classList.remove('over');
      const dropped = await collectDroppedFiles(e.dataTransfer);
      addFiles(dropped);
    });

    function addFiles(files) {
      const allowed = files.filter((f) => /\.(txt|md)$/i.test(f.name));
      const rejected = files.length - allowed.length;
      const seen = new Set(picked.map((f) => `${f.name}:${f.size}:${f.lastModified}`));
      const fresh = allowed.filter((f) => !seen.has(`${f.name}:${f.size}:${f.lastModified}`));
      picked = picked.concat(fresh);
      if (picked.length > 60) {
        picked = picked.slice(0, 60);
        toast('一次最多导入 60 个文件，多余的已忽略', 'error');
      }
      if (rejected > 0) toast(`已跳过 ${rejected} 个非 txt/md 文件`, 'error');
      if (!fresh.length && !picked.length) toast('没有可导入的 txt / md 文件', 'error');
      renderPicked();
    }

    function renderPicked() {
      goBtn.textContent = picked.length ? `开始拆书（${picked.length} 本）` : '开始拆书';
      if (!picked.length) {
        listBox.innerHTML = '<span class="picked-empty">尚未选择文件</span>';
        return;
      }
      const total = picked.reduce((sum, f) => sum + f.size, 0);
      const totalLabel = total < 1024 * 1024
        ? `${Math.max(1, Math.round(total / 1024))} KB`
        : `${(total / 1024 / 1024).toFixed(1)} MB`;
      const rows = picked.slice(0, 6).map((f) =>
        `<div class="picked-item"><span>${escapeHtml(f.webkitRelativePath || f.name)}</span>` +
        `<em>${(f.size / 1024).toFixed(0)} KB</em></div>`).join('');
      const more = picked.length > 6
        ? `<div class="picked-more">…还有 ${picked.length - 6} 个文件</div>` : '';
      listBox.innerHTML = `
        <div class="picked-head">
          <span>已选择 <b>${picked.length}</b> 个文件 · ${totalLabel}</span>
          <button class="mini-btn" id="picked-clear" title="清空">×</button>
        </div>
        <div class="picked-items">${rows}${more}</div>`;
      const clearBtn = root.querySelector('#picked-clear');
      if (clearBtn) clearBtn.addEventListener('click', () => { picked = []; renderPicked(); });
    }

    renderPicked();

    goBtn.addEventListener('click', async () => {
      const text = root.querySelector('#imp-text').value.trim();
      const genre = root.querySelector('#imp-genre').value.trim();
      const author = root.querySelector('#imp-author').value.trim();
      const useLlm = root.querySelector('#imp-llm').checked;

      if (!picked.length && text.length < 200) {
        toast('请选择文件/文件夹，或粘贴至少 200 字正文', 'error');
        return;
      }

      goBtn.disabled = true;
      root.querySelector('#progress-wrap').hidden = false;
      [...root.querySelectorAll('input, textarea, button')].forEach((el) => {
        if (el !== goBtn) el.disabled = true;
      });

      try {
        if (picked.length) {
          const form = new FormData();
          picked.forEach((f) => form.append('files', f, f.webkitRelativePath || f.name));
          form.append('genre', genre);
          form.append('author', author);
          form.append('use_llm', useLlm ? 'true' : 'false');

          goBtn.textContent = '上传中…';
          const res = await api('/api/kb/import-batch', { method: 'POST', body: form });
          if (!res.items.length) {
            throw new Error(res.skipped && res.skipped[0]
              ? `${res.skipped[0].filename}：${res.skipped[0].reason}`
              : '没有可导入的文件');
          }

          goBtn.textContent = '拆解中…';
          const batch = await pollBatch(res.items, (p, msg) => setProgress(root, p, msg));
          const beats = batch.jobs.reduce(
            (sum, j) => sum + ((j.result && j.result.beats) || 0), 0);
          const skipped = res.skipped ? res.skipped.length : 0;
          const failed = batch.failed;

          closeModal();
          await refreshNovels();
          await selectNovel(res.items[0].novel_id);
          toast(`已导入 ${res.items.length} 本 · ${beats} 张爽点卡${skipped ? ` · 跳过 ${skipped} 个` : ''}`);
          if (failed.length) {
            toast(`${failed.length} 本拆解失败：${failed[0].message || '未知错误'}`, 'error');
          }
        } else {
          const form = new FormData();
          form.append('title', '');
          form.append('author', author);
          form.append('genre', genre);
          form.append('use_llm', useLlm ? 'true' : 'false');
          form.append('text', text);

          goBtn.textContent = '拆解中…';
          const res = await api('/api/kb/import', { method: 'POST', body: form });
          const job = await pollJob(res.job_id, (p, msg) => setProgress(root, p, msg));
          const stats = job.result || {};

          closeModal();
          await refreshNovels();
          await selectNovel(res.novel_id);
          toast(`拆解完成：${stats.chapters || 0} 章 · ${stats.beats || 0} 个爽点`);
        }
      } catch (err) {
        toast(err.message, 'error');
        goBtn.disabled = false;
        goBtn.textContent = picked.length ? `开始拆书（${picked.length} 本）` : '开始拆书';
        [...root.querySelectorAll('input, textarea, button')].forEach((el) => { el.disabled = false; });
      }
    });
  }

  function setProgress(root, progress, message) {
    const pct = Math.round(Math.max(0, Math.min(1, progress)) * 100);
    root.querySelector('#progress-fill').style.width = pct + '%';
    root.querySelector('#progress-msg').textContent = message;
    root.querySelector('#progress-pct').textContent = pct + '%';
  }

  async function pollBatch(items, onProgress) {
    const total = items.length;
    const terminal = new Set(['done', 'error', 'interrupted', 'canceled']);
    for (;;) {
      const jobs = await Promise.all(
        items.map((it) => api(`/api/jobs/${it.job_id}`).catch(() => null)));
      const finished = jobs.filter((j) => j && terminal.has(j.status));
      const failed = jobs.filter((j) => j && j.status !== 'done' && terminal.has(j.status));
      const running = jobs.find((j) => j && (j.status === 'running' || j.status === 'queued'));
      const progress = jobs.reduce((sum, j) => {
        if (!j) return sum;
        return sum + (terminal.has(j.status) ? 1 : Math.max(0, Math.min(1, j.progress || 0)));
      }, 0) / total;
      if (onProgress) {
        onProgress(progress, `已完成 ${finished.length}/${total}${running ? ' · ' + (running.message || '拆解中') : ''}`);
      }
      if (finished.length === total) return { jobs, failed };
      await new Promise((r) => setTimeout(r, 900));
    }
  }

  async function collectDroppedFiles(dataTransfer) {
    if (!dataTransfer) return [];
    const items = [...(dataTransfer.items || [])];
    const entries = items
      .map((it) => (it.webkitGetAsEntry ? it.webkitGetAsEntry() : null))
      .filter(Boolean);
    if (!entries.length) return [...dataTransfer.files];

    const out = [];
    const readAll = (reader) => new Promise((resolve, reject) => {
      const acc = [];
      const step = () => reader.readEntries((batch) => {
        if (!batch.length) return resolve(acc);
        acc.push(...batch);
        step();
      }, reject);
      step();
    });
    const walk = async (entry) => {
      if (entry.isFile) {
        const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
        out.push(file);
      } else if (entry.isDirectory) {
        const children = await readAll(entry.createReader());
        for (const child of children) await walk(child);
      }
    };
    for (const entry of entries) await walk(entry);
    return out;
  }

  async function pollJob(jobId, onProgress) {
    let networkErrors = 0;
    for (;;) {
      let job;
      try {
        job = await api(`/api/jobs/${jobId}`);
        networkErrors = 0;
      } catch (err) {
        networkErrors += 1;
        if (networkErrors >= 6) throw err;
        await new Promise((r) => setTimeout(r, 1500));
        continue;
      }
      if (onProgress) onProgress(job.progress || 0, job.message || '处理中', job);
      if (job.status === 'done') return job;
      if (job.status === 'error' || job.status === 'interrupted' || job.status === 'canceled') {
        const fallback = { error: '拆解失败', interrupted: '拆解已中断', canceled: '已取消' }[job.status];
        const err = new Error(job.message || fallback);
        err.job = job;
        err.status = job.status;
        throw err;
      }
      await new Promise((r) => setTimeout(r, job.status === 'queued' ? 1200 : 800));
    }
  }

  $('#open-import').addEventListener('click', openImportModal);
  $('#open-import-top').addEventListener('click', openImportModal);
  $('#hero-import').addEventListener('click', openImportModal);

  // ---------------------------------------------------------------- inspirations

  async function openInspirations() {
    let items = [];
    try { items = await api('/api/inspirations'); } catch { /* ignore */ }

    const body = items.length ? items.map((it) => `
      <div class="insp-item" data-id="${it.id}">
        <h4>${escapeHtml(it.title)}</h4>
        <p>${escapeHtml(it.content)}</p>
        <div class="insp-foot">
          ${(it.tags || []).map((t) => `<span class="insp-tag">${escapeHtml(t)}</span>`).join('')}
          <button class="insp-delete" data-del="${it.id}">删除</button>
        </div>
      </div>`).join('') : '<div class="empty-note">还没有保存的灵感。<br>在对话里让 agent 保存方案，或点右上角「＋」。</div>';

    openModal(`
      <div class="modal-head">
        <div style="flex:1"><h3>灵感本</h3><p>从对话和知识库里沉淀下来的可执行方案。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body" id="insp-body">${body}</div>
      <div class="modal-foot"><button class="ghost-btn" data-close>关闭</button></div>
    `);
  }

  async function refreshInspCount() {
    try {
      const items = await api('/api/inspirations');
      $('#insp-count').textContent = items.length;
    } catch { /* ignore */ }
  }

  $('#open-inspirations').addEventListener('click', openInspirations);

  $('#modal-root').addEventListener('click', async (e) => {
    const del = e.target.closest('[data-del]');
    if (!del) return;
    try {
      await api(`/api/inspirations/${del.dataset.del}`, { method: 'DELETE' });
      del.closest('.insp-item').remove();
      refreshInspCount();
    } catch (err) { toast(err.message, 'error'); }
  });

  // ---------------------------------------------------------------- modal

  function openModal(html, opts = {}) {
    const root = $('#modal-root');
    root.innerHTML = `<div class="modal-overlay"><div class="modal ${opts.wide ? 'wide' : ''}">${html}</div></div>`;
    const overlay = root.firstElementChild;
    overlay.addEventListener('mousedown', (e) => {
      if (e.target === overlay) closeModal();
    });
    $$('[data-close]', root).forEach((b) => b.addEventListener('click', closeModal));
    return root.querySelector('.modal');
  }

  function closeModal() {
    $('#modal-root').innerHTML = '';
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeModal();
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      flushSave().then(() => toast('已保存'));
    }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      $('#chat-input').focus();
    }
  });

  // ---------------------------------------------------------------- engine badge

  function renderEngineBadge() {
    const badge = $('#engine-badge');
    if (!state.health) return;
    const rt = state.health.runtime;
    const searchLabel = rt.search && rt.search.enabled ? '可用' : '未配置';
    if (rt.model_enabled) {
      badge.className = 'engine-badge llm';
      badge.querySelector('.engine-text').textContent = `${rt.provider_label} · ${rt.model}`;
      badge.title = `已连接大模型（${rt.model_source === 'settings' ? '后台模型配置' : '环境变量'}）。拆书与对话都会使用模型能力。点击打开模型配置。联网搜索：${searchLabel}。`;
    } else {
      badge.className = 'engine-badge local';
      badge.querySelector('.engine-text').textContent = '本地演示引擎';
      badge.title = `未检测到模型 API Key。规则拆书与本地检索可用；点击打开后台「模型配置」填写 Key，或设置 NOVELBUDDY_API_KEY 后启用大模型。联网搜索：${searchLabel}。`;
    }
  }

  const engineBadge = $('#engine-badge');
  if (engineBadge) {
    engineBadge.style.cursor = 'pointer';
    engineBadge.addEventListener('click', () => {
      window.location.href = '/admin#model-section';
    });
  }

  // ---------------------------------------------------------------- boot

  async function boot() {
    applyTheme();
    applyFont();

    $$('#mode-switch button').forEach((b) => b.classList.toggle('active', b.dataset.mode === state.mode));
    renderKbScopeChips();
    if (state.mode !== 'deep') {
      $('#mode-desc').textContent = '快速对话：聚焦写作本身，不调用知识库。';
    }

    try {
      state.health = await api('/api/health');
      renderEngineBadge();
      fillTypeSelect();
    } catch (err) {
      toast('无法连接后端：' + err.message, 'error');
      return;
    }

    await refreshNovels();
    refreshInspCount();

    const params = new URLSearchParams(location.search);
    const wanted = params.get('novel');
    const last = store.get('nb.lastNovel', null);
    const target = [state.drafts, state.kbs].flat()
      .find((n) => n.id === wanted || n.id === last)
      || state.drafts[0] || state.kbs[0];
    if (target) await selectNovel(target.id);

    $('#theme-toggle').addEventListener('click', () => {
      state.theme = state.theme === 'dark' ? 'light' : 'dark';
      store.set('nb.theme', state.theme);
      applyTheme();
    });

    $('#font-minus').addEventListener('click', () => {
      state.fontSize = Math.max(14, state.fontSize - 1);
      store.set('nb.fontSize', state.fontSize);
      applyFont();
    });
    $('#font-plus').addEventListener('click', () => {
      state.fontSize = Math.min(26, state.fontSize + 1);
      store.set('nb.fontSize', state.fontSize);
      applyFont();
    });

    window.addEventListener('beforeunload', () => {
      if (state.current && state.current.kind === 'draft') {
        clearTimeout(state.saveTimer);
        saveNow();
      }
    });
  }

  function handleNovelListClick(e) {
    const del = e.target.closest('[data-del-novel]');
    if (del) {
      e.preventDefault();
      e.stopPropagation();
      confirmDeleteNovel(del.dataset.delNovel);
      return;
    }
    const item = e.target.closest('.novel-item');
    if (item) selectNovel(item.dataset.id);
  }

  function confirmDeleteNovel(id) {
    const novel = [...state.drafts, ...state.kbs].find((n) => n.id === id);
    if (!novel) return;
    const extra = novel.kind === 'draft'
      ? '该作品的章节/构思/记忆文件会一并从磁盘删除'
      : '该参考作品拆出的知识库卡片会一并删除';
    openModal(`
      <div class="modal-head">
        <div><h3>删除作品</h3><p>删除后不可恢复，${extra}。</p></div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body">
        <p class="del-warn">确定删除《${escapeHtml(novel.title)}》吗？</p>
      </div>
      <div class="modal-foot">
        <button class="ghost-btn" data-close>取消</button>
        <button class="primary-btn danger" id="confirm-del-novel">确认删除</button>
      </div>
    `);
    const btn = $('#confirm-del-novel');
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        if (state.current && state.current.id === id) await flushSave();
        await api(`/api/novels/${id}`, { method: 'DELETE' });
        closeModal();
        toast(`已删除《${novel.title}》`);
        const wasCurrent = state.current && state.current.id === id;
        if (wasCurrent) {
          state.current = null;
          state.currentFile = null;
          state.files = null;
          $('#doc-title').value = '';
          $('#breadcrumb .crumb-now').textContent = '未选择作品';
          $('#doc-actions').innerHTML = '';
          $('#file-section').hidden = true;
          $('#kb-view').hidden = true;
          $('#editor-view').hidden = false;
          editor.value = '';
          resetEditorHeight();
          updateWordCount();
          renderHero();
        }
        await refreshNovels();
        if (wasCurrent) {
          const next = state.drafts[0] || state.kbs[0];
          if (next) await selectNovel(next.id);
        }
      } catch (err) {
        btn.disabled = false;
        toast(err.message, 'error');
      }
    });
  }

  $('#draft-list').addEventListener('click', handleNovelListClick);
  $('#kb-list').addEventListener('click', handleNovelListClick);

  $('#main-menu-btn').addEventListener('click', (e) => {
    e.stopPropagation();
    $('#main-menu').hidden = !$('#main-menu').hidden;
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.main-menu-wrap')) $('#main-menu').hidden = true;
  });
  $('#menu-import').addEventListener('click', () => {
    $('#main-menu').hidden = true;
    openImportModal();
  });
  $('#menu-inspirations').addEventListener('click', () => {
    $('#main-menu').hidden = true;
    openInspirations();
  });

  boot();
})();
