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
    jobTimer: null,
    selection: '',
    session: store.get('nb.session', ''),
  };

  if (!state.session) {
    state.session = (crypto.randomUUID ? crypto.randomUUID() : 's_' + Date.now());
    store.set('nb.session', state.session);
  }

  // ---------------------------------------------------------------- api

  async function api(path, opts = {}) {
    const res = await fetch(path, opts);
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
    autoGrow($('#editor'));
  }

  // ---------------------------------------------------------------- novels

  async function refreshNovels() {
    const [novels, stats] = await Promise.all([
      api('/api/novels'),
      api('/api/stats').catch(() => null),
    ]);
    state.drafts = novels.filter((n) => n.kind === 'draft');
    state.kbs = novels.filter((n) => n.kind === 'kb');
    renderNovelLists();
    if (stats) {
      $('#rail-stats').textContent = `${stats.novels} 部参考作品 · ${stats.beats} 张爽点卡`;
    }
  }

  function novelItem(n, active) {
    const status = n.status === 'processing' ? 'processing' : '';
    const meta = n.kind === 'kb'
      ? (status ? '拆解中…' : `${n.beats || 0} 个爽点 · ${n.word_count || 0} 字`)
      : `${n.word_count || 0} 字`;
    return `<button class="novel-item ${active ? 'active' : ''}" data-id="${n.id}">
      <span class="ni-dot ${n.kind} ${status}"></span>
      <span class="ni-body">
        <span class="ni-title">${escapeHtml(n.title)}</span>
        <span class="ni-meta">${meta}</span>
      </span>
    </button>`;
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
    const novel = await api(`/api/novels/${id}`);
    state.current = novel;
    store.set('nb.lastNovel', id);
    $('#doc-title').value = novel.title;
    $('#breadcrumb').innerHTML = `<span class="crumb-dim">工作台</span><span class="crumb-sep">/</span><span class="crumb-now">${escapeHtml(novel.title)}</span>`;
    renderNovelLists();
    renderActions();
    loadMessages();
    renderChatEmpty();

    if (novel.kind === 'kb') {
      $('#editor-view').hidden = true;
      $('#kb-view').hidden = false;
      $('#foot-hint').textContent = '点击卡片查看完整爽点结构';
      $('#word-count').textContent = `${novel.word_count || 0} 字`;
      $('#doc-meta').textContent = `${novel.chapters || 0} 章 · ${novel.beats || 0} 个爽点 · ${novel.word_count || 0} 字`;
      $('#save-state').textContent = '参考作品';
      await loadBeats();
    } else {
      $('#editor-view').hidden = false;
      $('#kb-view').hidden = true;
      $('#foot-hint').textContent = 'Enter 自动缩进 · Tab 插入两个全角空格';
      const editor = $('#editor');
      editor.value = novel.content || '';
      autoGrow(editor);
      updateWordCount();
      $('#save-state').textContent = '已保存';
      renderHero();
      renderActions();
    }
    updateContextChip();
    $('#chat-input').focus({ preventScroll: true });
  }

  function renderActions() {
    const box = $('#doc-actions');
    if (!state.current) { box.innerHTML = ''; return; }
    if (state.current.kind === 'kb') {
      box.innerHTML = `<button class="line-btn" id="btn-reextract">重新拆书</button>`;
    } else {
      box.innerHTML = `<button class="line-btn" id="btn-format">一键排版</button>`;
    }
  }

  function renderHero() {
    const hero = $('#empty-hero');
    if (!hero) return;
    const empty = !state.current || state.current.kind !== 'draft' || !$('#editor').value.trim();
    hero.classList.toggle('hidden', !empty);
  }

  // ---------------------------------------------------------------- editor

  const editor = $('#editor');

  function autoGrow(el) {
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.max(el.scrollHeight, 260) + 'px';
  }

  function updateWordCount() {
    const count = wordCount(editor.value);
    $('#word-count').textContent = `${count} 字`;
    if (state.current && state.current.kind === 'draft') {
      $('#doc-meta').textContent = state.current.genre
        ? `题材：${state.current.genre} · ${count} 字`
        : `${count} 字`;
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
    state.current.content = editor.value;
    updateWordCount();
    autoGrow(editor);
    renderHero();
    scheduleSave();
    updateContextChip();
  });

  editor.addEventListener('mouseup', updateContextChip);
  editor.addEventListener('keyup', updateContextChip);

  function scheduleSave() {
    $('#save-state').textContent = '保存中…';
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => saveNow(), 700);
  }

  async function saveNow() {
    if (!state.current || state.current.kind !== 'draft' || state.saving) return;
    state.saving = true;
    try {
      const updated = await api(`/api/novels/${state.current.id}`, jsonReq('PUT', {
        content: editor.value,
        title: $('#doc-title').value.trim() || '未命名作品',
      }));
      state.current.content = updated.content;
      state.current.word_count = updated.word_count;
      state.current.title = updated.title;
      $('#save-state').textContent = '已保存';
      const item = state.drafts.find((n) => n.id === state.current.id);
      if (item) {
        item.word_count = updated.word_count;
        item.title = updated.title;
        renderNovelLists();
      }
    } catch (err) {
      $('#save-state').textContent = '保存失败';
      toast(err.message, 'error');
    } finally {
      state.saving = false;
    }
  }

  async function flushSave() {
    clearTimeout(state.saveTimer);
    if (state.current && state.current.kind === 'draft' && state.current.content !== editor.value) {
      await saveNow();
    }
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
    if (e.target.id === 'btn-format') {
      try {
        const res = await api(`/api/novels/${state.current.id}/indent`, { method: 'POST' });
        editor.value = res.content;
        state.current.content = res.content;
        autoGrow(editor);
        updateWordCount();
        $('#save-state').textContent = '已保存';
        toast('已按段落统一缩进');
      } catch (err) { toast(err.message, 'error'); }
    }
    if (e.target.id === 'btn-reextract') {
      await reextract();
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
    const params = new URLSearchParams({
      q: $('#kb-query').value.trim(),
      type: $('#kb-type').value,
      min_intensity: '0',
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
      grid.innerHTML = `<div class="empty-note" style="grid-column:1/-1">
        没有命中卡片。${state.current.status === 'processing' ? '这本书还在拆解中…' : '换个关键词，或点右上角「重新拆书」。'}
      </div>`;
      return;
    }
    summary.textContent = `${res.label} · 命中 ${res.results.length} 条 · 强度加权排序`;
    grid.innerHTML = res.results.map((b) => {
      const stars = Array.from({ length: 5 }, (_, i) =>
        `<i class="${i < b.intensity ? 'on' : ''}"></i>`).join('');
      const tags = (b.tags || []).slice(0, 3)
        .map((t) => `<span class="bc-tag">${escapeHtml(t)}</span>`).join('');
      return `<button class="beat-card" data-id="${b.id}" style="--beat-color:${b.type_color}">
        <div class="bc-head">
          <span class="beat-type">${escapeHtml(b.type_name)}</span>
          <span class="beat-int">${stars}</span>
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

  async function reextract() {
    if (!state.current || state.current.kind !== 'kb') return;
    const summary = $('#kb-summary');
    summary.textContent = '已提交拆书任务…';
    try {
      const { job_id } = await api(`/api/kb/${state.current.id}/extract?use_llm=true`, { method: 'POST' });
      await pollJob(job_id, (p, msg) => {
        summary.textContent = `${msg} · ${Math.round(p * 100)}%`;
      });
      toast('拆解完成');
      await refreshNovels();
      await selectNovel(state.current.id);
    } catch (err) {
      summary.textContent = '拆解失败';
      toast(err.message, 'error');
    }
  }

  // ---------------------------------------------------------------- beat modal

  async function openBeatModal(id) {
    let beat;
    try { beat = await api(`/api/beats/${id}`); }
    catch (err) { toast(err.message, 'error'); return; }

    const stars = Array.from({ length: 5 }, (_, i) =>
      `<i class="${i < beat.intensity ? 'on' : ''}"></i>`).join('');
    const tags = (beat.tags || []).map((t) => `<span>${escapeHtml(t)}</span>`).join('');

    openModal(`
      <div class="modal-head">
        <div style="flex:1">
          <div class="bd-head">
            <span class="beat-type" style="--beat-color:${beat.type_color};color:${beat.type_color};background:${beat.type_color}18;border-color:${beat.type_color}33">${escapeHtml(beat.type_name)}</span>
            <span class="beat-int">${stars}</span>
            <span style="font-size:11px;color:var(--muted)">强度 ${beat.intensity}/5</span>
          </div>
          <h3 class="bd-title">${escapeHtml(beat.title)}</h3>
          <div class="bd-src">《${escapeHtml(beat.novel_title || '')}》 ${escapeHtml(beat.chapter_title || '')}</div>
        </div>
        <button class="modal-close" data-close>×</button>
      </div>
      <div class="modal-body beat-detail">
        <div class="bd-section"><h4>剧情概要</h4><p>${escapeHtml(beat.summary)}</p></div>
        <div class="bd-section"><h4>爽感机制</h4><p>${escapeHtml(beat.mechanism)}</p></div>
        <div class="bd-section"><h4>可迁移模板</h4><p>${escapeHtml(beat.template)}</p></div>
        <div class="bd-section"><h4>原文场景</h4><div class="bd-excerpt">${escapeHtml(beat.scene_text || beat.excerpt || '')}</div></div>
        <div class="bd-tags">${tags}</div>
      </div>
      <div class="modal-foot">
        <button class="line-btn" data-action="analyze">用这个结构写一段</button>
        <button class="primary-btn" data-action="cite">引用到对话</button>
      </div>
    `, { wide: true });

    const root = $('#modal-root');
    root.querySelector('[data-action="cite"]').addEventListener('click', () => {
      closeModal();
      switchMode('deep');
      const input = $('#chat-input');
      input.value = `参考【${beat.type_name}·${beat.title}】的结构，帮我设计一段适合我新书的类似桥段。只保留“压制→反转→反应”的节奏，换掉人物和世界观。`;
      autoGrowChat();
      input.focus();
    });
    root.querySelector('[data-action="analyze"]').addEventListener('click', () => {
      closeModal();
      switchMode('deep');
      const input = $('#chat-input');
      input.value = `把【${beat.title}】这个爽点拆成可执行的写作步骤：需要哪些前置铺垫、反转底牌、旁观者反应？我的主角设定是：`;
      autoGrowChat();
      input.focus();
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
    plot_outline: '生成分章大纲',
    save_inspiration: '保存灵感',
    kb_overview: '查看知识库',
  };

  function msgKey() {
    return `nb.msgs.${state.current ? state.current.id : 'none'}.${state.mode}`;
  }

  function loadMessages() {
    state.messages[state.mode] = store.get(msgKey(), []);
    renderMessages();
  }

  function saveMessages() {
    store.set(msgKey(), state.messages[state.mode]);
  }

  function renderChatEmpty() {
    const empty = !state.messages[state.mode].length;
    $('#chat-empty').style.display = empty ? '' : 'none';
    const isDeep = state.mode === 'deep';
    $('#chat-empty-desc').textContent = isDeep
      ? '深度模式已连接网文知识库。要参考桥段、找同类结构，直接问。'
      : '快速模式聚焦写作本身，不调用知识库。切到深度可以检索参考桥段。';
  }

  function renderMessages() {
    messagesBox.innerHTML = '';
    state.messages[state.mode].forEach((msg) => {
      messagesBox.appendChild(messageNode(msg));
    });
    renderChatEmpty();
    scrollChatToBottom(true);
  }

  function toolRow(msg) {
    if (!msg.tools || !msg.tools.length) return '';
    return '<div class="tool-row">' + msg.tools.map((t) =>
      `<span class="tool-chip ${t.done ? 'done' : ''}">${t.done ? '✓' : '<i class="spin"></i>'}${escapeHtml(TOOL_LABELS[t.name] || t.name || '工具')}</span>`
    ).join('') + '</div>';
  }

  function refsRow(msg) {
    if (!msg.refs || !msg.refs.length) return '';
    return '<div class="refs">' + msg.refs.map((r) =>
      `<button class="ref-chip" data-beat="${r.id}" title="查看爽点卡">${escapeHtml(r.type_name || '')} · ${escapeHtml(truncate(r.title || '', 22))}</button>`
    ).join('') + '</div>';
  }

  function messageNode(msg, streaming = false) {
    const wrap = document.createElement('div');
    wrap.className = `msg ${msg.role}`;
    if (msg.role === 'user') {
      wrap.innerHTML = `<div class="avatar">我</div><div class="bubble"></div>`;
      wrap.querySelector('.bubble').textContent = msg.content;
      return wrap;
    }
    wrap.innerHTML = `<div class="avatar">N</div><div class="bubble">
      <div class="tool-slot"></div>
      <div class="md ${streaming ? 'stream-caret' : ''}">${renderMarkdown(msg.content)}</div>
      ${msg.error ? `<div class="msg-error">${escapeHtml(msg.error)}</div>` : ''}
      <div class="ref-slot">${refsRow(msg)}</div>
    </div>`;
    wrap.querySelector('.tool-slot').innerHTML = toolRow(msg);
    return wrap;
  }

  function refreshAssistantNode(node, msg, streaming) {
    node.querySelector('.tool-slot').innerHTML = toolRow(msg);
    node.querySelector('.ref-slot').innerHTML = refsRow(msg);
    const md = node.querySelector('.md');
    md.innerHTML = renderMarkdown(msg.content);
    md.classList.toggle('stream-caret', !!streaming);
    const err = node.querySelector('.msg-error');
    if (msg.error) {
      if (err) err.textContent = msg.error;
      else node.querySelector('.bubble').insertAdjacentHTML('beforeend', `<div class="msg-error">${escapeHtml(msg.error)}</div>`);
    }
  }

  messagesBox.addEventListener('click', (e) => {
    const chip = e.target.closest('[data-beat]');
    if (chip) openBeatModal(chip.dataset.beat);
    const sug = e.target.closest('.suggestions button');
    if (sug) { /* handled separately */ }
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

  chatInput.addEventListener('input', autoGrowChat);

  chatInput.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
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

  function switchMode(mode) {
    if (state.streaming || mode === state.mode) return;
    state.mode = mode;
    store.set('nb.mode', mode);
    $$('#mode-switch button').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
    $('#mode-desc').textContent = mode === 'deep'
      ? '深度对话：可检索爽点知识库，引用真实作品结构。'
      : '快速对话：聚焦写作本身，不调用知识库。';
    loadMessages();
  }

  $$('#mode-switch button').forEach((btn) => {
    btn.addEventListener('click', () => switchMode(btn.dataset.mode));
  });

  $('#chat-clear').addEventListener('click', () => {
    if (state.streaming) return;
    state.messages[state.mode] = [];
    saveMessages();
    renderMessages();
    toast('已清空当前对话');
  });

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

    const selection = currentSelection();
    const draft = state.current.kind === 'draft' ? editor.value : '';
    const history = state.messages[state.mode].slice(-12).map((m) => ({
      role: m.role, content: m.content,
    }));

    const userMsg = { role: 'user', content: text };
    const assistantMsg = { role: 'assistant', content: '', tools: [], refs: [] };
    state.messages[state.mode].push(userMsg, assistantMsg);
    messagesBox.appendChild(messageNode(userMsg));
    const node = messageNode(assistantMsg, true);
    messagesBox.appendChild(node);
    renderChatEmpty();
    saveMessages();
    scrollChatToBottom(true);

    chatInput.value = '';
    autoGrowChat();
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
        selection,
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
      scrollChatToBottom();
    }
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
    for (let i = 0; i < 800; i += 1) {
      const jobs = await Promise.all(
        items.map((it) => api(`/api/jobs/${it.job_id}`).catch(() => null)));
      const ok = jobs.filter((j) => j && j.status === 'done');
      const failed = jobs.filter((j) => j && j.status === 'error');
      const running = jobs.find((j) => j && (j.status === 'running' || j.status === 'queued'));
      const progress = (ok.length + failed.length + (running ? (running.progress || 0) : 0)) / total;
      if (onProgress) {
        onProgress(progress, `已完成 ${ok.length}/${total}${running ? ' · ' + (running.message || '拆解中') : ''}`);
      }
      if (ok.length + failed.length === total) return { jobs, failed };
      await new Promise((r) => setTimeout(r, 700));
    }
    throw new Error('批量拆解超时');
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
    for (let i = 0; i < 400; i += 1) {
      const job = await api(`/api/jobs/${jobId}`);
      if (onProgress) onProgress(job.progress || 0, job.message || '处理中');
      if (job.status === 'done') return job;
      if (job.status === 'error') throw new Error(job.message || '拆解失败');
      await new Promise((r) => setTimeout(r, 700));
    }
    throw new Error('任务超时');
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
    if (rt.model_enabled) {
      badge.className = 'engine-badge llm';
      badge.querySelector('.engine-text').textContent = `${rt.provider_label} · ${rt.model}`;
      badge.title = '已连接大模型。拆书与对话都会使用模型能力。';
    } else {
      badge.className = 'engine-badge local';
      badge.querySelector('.engine-text').textContent = '本地演示引擎';
      badge.title = '未检测到模型 API Key。规则拆书与本地检索可用；设置 NOVELBUDDY_API_KEY 后启用大模型。';
    }
  }

  // ---------------------------------------------------------------- boot

  async function boot() {
    applyTheme();
    applyFont();

    $$('#mode-switch button').forEach((b) => b.classList.toggle('active', b.dataset.mode === state.mode));
    $('#mode-desc').textContent = state.mode === 'deep'
      ? '深度对话：可检索爽点知识库，引用真实作品结构。'
      : '快速对话：聚焦写作本身，不调用知识库。';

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

  $('#draft-list').addEventListener('click', (e) => {
    const item = e.target.closest('.novel-item');
    if (item) selectNovel(item.dataset.id);
  });
  $('#kb-list').addEventListener('click', (e) => {
    const item = e.target.closest('.novel-item');
    if (item) selectNovel(item.dataset.id);
  });

  boot();
})();
