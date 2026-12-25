(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const tokenInput = $('#admin-token');
  tokenInput.value = localStorage.getItem('nb.adminToken') || '';

  const fmt = (n) => {
    n = Number(n || 0);
    if (n >= 1000000) return (n / 1000000).toFixed(2) + 'M';
    if (n >= 1000) return (n / 1000).toFixed(1) + 'K';
    return String(n);
  };
  const money = (cost) => cost && cost.priced ? `¥${Number(cost.total || 0).toFixed(2)}` : '—';
  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  const pill = (status) => `<span class="pill ${esc(status)}">${esc(status)}</span>`;

  function authHeaders(extra = {}) {
    const headers = { ...extra };
    const token = tokenInput.value.trim();
    if (token) headers['X-Admin-Token'] = token;
    return headers;
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, { ...opts, headers: authHeaders(opts.headers || {}) });
    if (!res.ok) {
      let detail = '';
      try { detail = (await res.json()).detail; } catch { /* ignore */ }
      throw new Error(detail || `请求失败 ${res.status}`);
    }
    const ct = res.headers.get('content-type') || '';
    return ct.includes('application/json') ? res.json() : res.text();
  }

  function table(id, headers, rows) {
    const node = $(id);
    node.querySelector('thead').innerHTML = '<tr>' + headers.map((h) =>
      `<th class="${h.num ? 'num' : ''}">${esc(h.label)}</th>`).join('') + '</tr>';
    node.querySelector('tbody').innerHTML = rows.length ? rows.map((cells) =>
      '<tr>' + cells.map((cell, i) => {
        const h = headers[i];
        return `<td class="${h.num ? 'num' : ''}">${cell}</td>`;
      }).join('') + '</tr>').join('')
      : `<tr><td colspan="${headers.length}" class="muted">暂无数据</td></tr>`;
  }

  function usageOf(result) {
    const usage = (result && result.usage) || {};
    const totals = usage.totals || {};
    return {
      tokens: Number(totals.prompt_tokens || 0) + Number(totals.completion_tokens || 0),
      cost: usage.cost || {},
    };
  }

  async function load() {
    try {
      const [overview, books, jobs, report] = await Promise.all([
        api('/api/admin/overview'),
        api('/api/admin/books?limit=200'),
        api('/api/admin/jobs?limit=100'),
        api('/api/admin/report?days=30'),
      ]);
      renderOverview(overview);
      renderJobs(jobs);
      renderBooks(books);
      renderModels(overview.models || {});
      renderDaily(report.daily || []);
    } catch (err) {
      $('#cards').innerHTML = `<div class="card"><div class="label">加载失败</div><div class="note">${esc(err.message)}</div></div>`;
    }
  }

  function renderOverview(data) {
    const stats = data.stats || {};
    const usage = data.usage || {};
    const tokenTotal = Number(usage.prompt_tokens || 0) + Number(usage.completion_tokens || 0);
    const cards = [
      ['参考书目', stats.novels || 0, '知识库收录'],
      ['卡片总数', stats.cards || 0, `桥段 ${stats.beats || 0} · 故事 ${stats.stories || 0} · 人设 ${stats.characters || 0}`],
      ['累计 tokens', fmt(tokenTotal), `输入 ${fmt(usage.prompt_tokens)} · 输出 ${fmt(usage.completion_tokens)}`],
      ['累计费用', money(usage.cost), usage.priced ? '按配置单价估算' : '未配置单价'],
      ['重复跳过', usage.duplicates || 0, '整本/同构预筛命中'],
      ['预筛跳过章节', usage.triage_skipped || 0, '未进入桥段抽取'],
    ];
    $('#cards').innerHTML = cards.map(([label, value, note]) => `
      <div class="card"><div class="label">${esc(label)}</div>
      <div class="value">${esc(value)}</div><div class="note">${esc(note)}</div></div>`).join('');
  }

  function renderJobs(jobs) {
    const rows = (jobs || []).map((job) => {
      const usage = usageOf(job.result);
      return [
        esc((job.created_at || '').replace('T', ' ').slice(0, 19)),
        esc(job.novel_title || '—'),
        pill(job.status),
        fmt(usage.tokens),
        money(usage.cost),
        String(job.result?.triage_skipped || 0),
        String(job.result?.deduped || 0),
        job.result?.skipped ? '<span class="duplicate">是</span>' : '否',
      ];
    });
    table('#jobs', [
      { label: '时间' }, { label: '书目' }, { label: '状态' },
      { label: 'tokens', num: true }, { label: '费用', num: true },
      { label: '预筛跳过', num: true }, { label: '去重', num: true },
      { label: '重复书' },
    ], rows);
  }

  function renderBooks(books) {
    const rows = (books || []).map((b) => {
      const job = b.last_job || {};
      const usage = job.usage || {};
      const cost = usage.cost || {};
      return [
        esc(b.title || ''),
        pill(b.status),
        fmt(b.word_count),
        String(b.beats || 0),
        String(b.stories || 0),
        String(b.characters || 0),
        b.avg_quality ? Number(b.avg_quality).toFixed(1) : '—',
        money(cost),
        esc((b.updated_at || '').replace('T', ' ').slice(0, 16)),
      ];
    });
    table('#books', [
      { label: '书名' }, { label: '状态' }, { label: '字数', num: true },
      { label: '桥段', num: true }, { label: '故事', num: true }, { label: '人设', num: true },
      { label: '质量均分', num: true }, { label: '最近费用', num: true }, { label: '更新时间' },
    ], rows);
  }

  function renderModels(models) {
    const rows = Object.entries(models).map(([name, m]) => [
      esc(name),
      String(m.calls || 0),
      fmt(m.prompt_tokens),
      fmt(m.completion_tokens),
      `¥${Number(m.cost || 0).toFixed(4)}`,
    ]);
    table('#models', [
      { label: '模型' }, { label: '调用', num: true },
      { label: '输入 tokens', num: true }, { label: '输出 tokens', num: true },
      { label: '费用', num: true },
    ], rows);
  }

  function renderDaily(daily) {
    const rows = (daily || []).map((d) => [
      esc(d.date),
      String(d.jobs || 0),
      fmt(Number(d.prompt_tokens || 0) + Number(d.completion_tokens || 0)),
      d.priced ? `¥${Number(d.cost || 0).toFixed(2)}` : '—',
    ]);
    table('#daily', [
      { label: '日期' }, { label: '任务', num: true },
      { label: 'tokens', num: true }, { label: '费用', num: true },
    ], rows);
  }

  // ------------------------------------------------------- agent assets

  const ASSET_CONFIG = {
    skills: {
      label: '技能',
      listKey: 'skills',
      endpoint: '/api/admin/skills',
      importEndpoint: '/api/admin/skills/import',
      searchPlaceholder: '搜索技能…',
      namePlaceholder: '技能目录名（新建时填写）',
      emptyText: '没有匹配的技能',
      newTitle: '新建技能',
      newMeta: '填写目录名与 SKILL.md 内容',
      editorPlaceholder: '从左侧选择技能，或点「＋ 新建」创建新技能。',
      newTemplate: () => [
        '---',
        'name: 新技能',
        'description: 写清楚什么时候使用这个技能',
        '---',
        '',
        '# 新技能',
        '',
        '## 什么时候用',
        '- ',
        '',
        '## 流程',
        '1. ',
        '',
        '## 输出格式',
        '- ',
      ].join('\n'),
    },
    roles: {
      label: '角色',
      listKey: 'roles',
      endpoint: '/api/admin/agents/roles',
      importEndpoint: '/api/admin/agents/roles',
      searchPlaceholder: '搜索角色…',
      namePlaceholder: '角色名（新建时填写）',
      emptyText: '没有匹配的角色',
      newTitle: '新建角色',
      newMeta: '填写角色名与职责配置（frontmatter + Markdown）',
      editorPlaceholder: '从左侧选择角色，或点「＋ 新建」创建新角色。',
      newTemplate: () => [
        '---',
        'name: 新角色',
        'title: 新角色',
        'description: 这个角色负责什么、什么时候使用',
        'stage: 通用',
        'order: 99',
        'enabled: true',
        'tools: read_draft, read_chapter, story_post_check',
        'skills: 审稿诊断',
        '---',
        '',
        '# 新角色',
        '',
        '## 职责',
        '- ',
        '',
        '## 工作方法',
        '1. ',
        '',
        '## 输入与输出',
        '- ',
        '',
        '## 边界',
        '- ',
      ].join('\n'),
    },
    tools: {
      label: '工具',
      listKey: 'tools',
      endpoint: '/api/admin/agents/tools',
      importEndpoint: '/api/admin/agents/tools',
      searchPlaceholder: '搜索工具…',
      namePlaceholder: '工具名（如 my_workflow，新建时填写）',
      emptyText: '没有匹配的工具',
      newTitle: '新建流程工具',
      newMeta: '自定义工具是提示词流程模板，由现有内置工具执行，不运行任意代码',
      editorPlaceholder: '从左侧选择工具定义，或点「＋ 新建」创建自定义流程工具。',
      newTemplate: () => [
        '---',
        'name: new_workflow',
        'title: 新流程工具',
        'description: 一句话说明什么时候使用这个流程工具',
        'category: 自定义',
        'kind: prompt',
        'enabled: true',
        'read_only: true',
        'roles: ',
        '---',
        '',
        '# 新流程工具',
        '',
        '## 什么时候用',
        '- ',
        '',
        '## 流程',
        '1. 先用 read_chapter / list_files 读取需要的材料',
        '2. ',
        '',
        '## 输出格式',
        '- ',
      ].join('\n'),
    },
  };

  let currentType = 'skills';
  let assets = [];
  let selectedAsset = '';
  let editingNew = false;
  let assetChatStreaming = false;
  let chatHistory = [];
  try {
    const raw = JSON.parse(localStorage.getItem('nb.adminSkillChat') || '[]');
    if (Array.isArray(raw)) chatHistory = raw;
  } catch { chatHistory = []; }

  function cfg() { return ASSET_CONFIG[currentType]; }

  function saveChat() {
    try {
      localStorage.setItem('nb.adminSkillChat', JSON.stringify(chatHistory.slice(-30)));
    } catch { /* ignore */ }
  }

  function assetStatus(message, cls = '') {
    const el = $('#skill-status');
    el.textContent = message || '';
    el.className = 'muted ' + cls;
  }

  function applyConfigToUi() {
    const c = cfg();
    document.querySelectorAll('.asset-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.assetType === currentType);
    });
    $('#skill-search').placeholder = c.searchPlaceholder;
    $('#skill-name-input').placeholder = c.namePlaceholder;
    $('#skill-import-name').placeholder = `${c.label}名（可留空，自动识别）`;
    $('#skill-editor').placeholder = c.editorPlaceholder;
    $('#skill-chat-input').placeholder = '让 agent 列出、查看、优化、新增、导入或删除技能/角色/工具…';
    if (!selectedAsset && !editingNew) {
      $('#skill-editor-name').textContent = `未选择${c.label}`;
    }
  }

  function renderAssetList() {
    const c = cfg();
    const q = ($('#skill-search').value || '').trim().toLowerCase();
    const rows = assets.filter((s) => {
      const extra = currentType === 'roles'
        ? [s.stage, ...(s.tools || []), ...(s.skills || [])].join(' ')
        : currentType === 'tools'
          ? [s.category, s.kind, ...(s.roles || [])].join(' ')
          : '';
      return !q || [s.name, s.title, s.description, extra].join(' ').toLowerCase().includes(q);
    });
    const box = $('#skills-list');
    if (!rows.length) {
      box.innerHTML = `<div class="muted" style="padding:10px;font-size:12px">${esc(c.emptyText)}</div>`;
      return;
    }
    box.innerHTML = rows.map((s) => {
      const flags = [];
      if (s.has_backup) flags.push('有备份');
      if (s.enabled === false) flags.push('已停用');
      if (currentType === 'tools' && s.kind === 'prompt') flags.push('自定义流程');
      if (currentType === 'roles' && s.stage) flags.push(s.stage);
      const meta = `${s.name}${flags.length ? ' · ' + flags.join(' · ') : ''}`;
      return `
        <button class="skill-item ${!editingNew && s.name === selectedAsset ? 'active' : ''}" data-asset="${esc(s.name)}">
          <b>${esc(s.title || s.name)}</b>
          <span>${esc(meta)}</span>
          <p>${esc(s.description || '（无描述）')}</p>
        </button>`;
    }).join('');
  }

  function resetEditor() {
    selectedAsset = '';
    editingNew = false;
    const c = cfg();
    $('#skill-editor-name').textContent = `未选择${c.label}`;
    $('#skill-editor-meta').textContent = '';
    $('#skill-name-input').value = '';
    $('#skill-name-input').disabled = true;
    $('#skill-editor').value = '';
    assetStatus('');
    renderAssetList();
  }

  async function loadAssets() {
    const c = cfg();
    try {
      const data = await api(c.endpoint);
      assets = data[c.listKey] || [];
      renderAssetList();
      if (selectedAsset && !assets.some((s) => s.name === selectedAsset) && !editingNew) {
        resetEditor();
      }
    } catch (err) {
      $('#skills-list').innerHTML =
        `<div class="muted" style="padding:10px;font-size:12px">加载失败：${esc(err.message)}</div>`;
    }
  }

  async function openAsset(name) {
    const c = cfg();
    try {
      const asset = await api(`${c.endpoint}/${encodeURIComponent(name)}`);
      selectedAsset = asset.name;
      editingNew = false;
      $('#skill-editor-name').textContent = asset.title || asset.name;
      const extra = [];
      if (asset.path) extra.push(asset.path);
      if (asset.updated_at) extra.push((asset.updated_at || '').replace('T', ' ').slice(0, 19));
      if (asset.has_backup) extra.push('有备份');
      if (asset.enabled === false) extra.push('已停用');
      $('#skill-editor-meta').textContent = extra.join(' · ');
      $('#skill-name-input').value = asset.name;
      $('#skill-name-input').disabled = true;
      $('#skill-editor').value = asset.content || '';
      assetStatus('');
      renderAssetList();
    } catch (err) {
      assetStatus(`加载失败：${err.message}`, 'err');
    }
  }

  function startNewAsset() {
    const c = cfg();
    selectedAsset = '';
    editingNew = true;
    $('#skill-editor-name').textContent = c.newTitle;
    $('#skill-editor-meta').textContent = c.newMeta;
    $('#skill-name-input').value = '';
    $('#skill-name-input').disabled = false;
    $('#skill-editor').value = c.newTemplate();
    assetStatus('');
    renderAssetList();
    $('#skill-name-input').focus();
  }

  async function saveAsset() {
    const c = cfg();
    const content = $('#skill-editor').value;
    const name = $('#skill-name-input').value.trim();
    const btn = $('#skill-save');
    btn.disabled = true;
    try {
      let asset;
      if (editingNew || !selectedAsset) {
        if (!name) throw new Error(`请填写${c.label}名`);
        asset = await api(c.endpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, content }),
        });
      } else {
        asset = await api(`${c.endpoint}/${encodeURIComponent(selectedAsset)}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ content }),
        });
      }
      selectedAsset = asset.name;
      editingNew = false;
      await loadAssets();
      await openAsset(asset.name);
      assetStatus(`已保存 ${asset.path || asset.name}`, 'ok');
    } catch (err) {
      assetStatus(`保存失败：${err.message}`, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function deleteAsset() {
    const c = cfg();
    if (!selectedAsset) {
      assetStatus(`先从左侧选择要删除的${c.label}`, 'err');
      return;
    }
    const name = selectedAsset;
    if (!window.confirm(`确定删除${c.label}「${name}」吗？会移入 .trash 备份。`)) return;
    try {
      const res = await api(`${c.endpoint}/${encodeURIComponent(name)}`, { method: 'DELETE' });
      resetEditor();
      await loadAssets();
      assetStatus(`已删除「${name}」，备份在 ${res.archived}`, 'ok');
    } catch (err) {
      assetStatus(`删除失败：${err.message}`, 'err');
    }
  }

  function toggleImport(open) {
    const panel = $('#skill-import-panel');
    panel.hidden = typeof open === 'boolean' ? !open : !panel.hidden;
    if (!panel.hidden) $('#skill-import-content').focus();
  }

  async function submitImport() {
    const c = cfg();
    const content = $('#skill-import-content').value.trim();
    const name = $('#skill-import-name').value.trim();
    const msgEl = $('#skill-import-msg');
    if (!content) {
      msgEl.textContent = '请粘贴资产文档内容或选择 .md 文件';
      return;
    }
    msgEl.textContent = '导入中…';
    try {
      const asset = await api(c.importEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content, name }),
      });
      msgEl.textContent = `已导入：${asset.path || asset.name}`;
      $('#skill-import-content').value = '';
      $('#skill-import-name').value = '';
      toggleImport(false);
      await loadAssets();
      await openAsset(asset.name);
      assetStatus(`已导入 ${asset.path || asset.name}`, 'ok');
    } catch (err) {
      msgEl.textContent = `导入失败：${err.message}`;
    }
  }

  function switchAssetType(type) {
    if (!ASSET_CONFIG[type] || type === currentType) return;
    currentType = type;
    assets = [];
    selectedAsset = '';
    editingNew = false;
    applyConfigToUi();
    resetEditor();
    $('#skill-editor-name').textContent = `未选择${cfg().label}`;
    loadAssets();
  }

  const chatBox = $('#skill-chat-messages');
  const TOOL_LABELS = {
    list_skills: '查看技能列表',
    read_skill: '读取技能原文',
    list_skill_resources: '查看技能资源',
    read_skill_resource: '读取技能资源',
    write_skill: '更新技能',
    create_skill: '新建技能',
    import_skill: '导入技能',
    delete_skill: '删除技能',
    list_roles: '查看角色列表',
    read_role: '读取角色职责',
    write_role: '更新角色',
    create_role: '新建角色',
    delete_role: '删除角色',
    list_tool_defs: '查看工具定义',
    read_tool_def: '读取工具定义',
    write_tool_def: '更新工具定义',
    create_tool_def: '新建流程工具',
    delete_tool_def: '删除工具定义',
  };

  function renderChat(draft = null, toolText = '') {
    const msgs = chatHistory.slice();
    if (draft !== null) msgs.push({ role: 'assistant', content: draft, pending: true });
    chatBox.innerHTML = msgs.map((m) => `
      <div class="smsg ${m.role === 'user' ? 'user' : 'assistant'}">${
        m.role === 'assistant' && m.pending && toolText
          ? `<div class="tool-note">${esc(toolText)}</div>` : ''
      }${esc(m.content || '')}</div>`).join('');
    chatBox.scrollTop = chatBox.scrollHeight;
  }

  async function sendAssetChat() {
    if (assetChatStreaming) return;
    const input = $('#skill-chat-input');
    const message = input.value.trim();
    if (!message) return;
    const historyForApi = chatHistory.slice(-12).map((m) => ({ role: m.role, content: m.content }));
    chatHistory.push({ role: 'user', content: message });
    saveChat();
    input.value = '';
    const btn = $('#skill-chat-send');
    btn.disabled = true;
    assetChatStreaming = true;
    let answer = '';
    let toolText = '';
    renderChat('', '思考中…');
    const prevNames = assets.map((s) => s.name);
    try {
      const res = await fetch('/api/admin/agents/chat', {
        method: 'POST',
        headers: authHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ message, history: historyForApi, asset_type: currentType }),
      });
      if (!res.ok) {
        let detail = '';
        try { detail = (await res.json()).detail; } catch { /* ignore */ }
        throw new Error(detail || `请求失败 ${res.status}`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          for (const line of chunk.split('\n')) {
            if (!line.startsWith('data:')) continue;
            let ev;
            try { ev = JSON.parse(line.slice(5).trim()); } catch { continue; }
            if (ev.type === 'delta') {
              answer += ev.text || '';
              renderChat(answer, toolText);
            } else if (ev.type === 'tool' && ev.state === 'start') {
              toolText = `正在调用：${TOOL_LABELS[ev.name] || ev.name}`;
              renderChat(answer, toolText);
            } else if (ev.type === 'tool' && ev.state === 'end') {
              toolText = '';
              renderChat(answer, toolText);
            } else if (ev.type === 'error') {
              answer += `\n\n[错误] ${ev.text || ''}`;
              renderChat(answer, '');
            }
          }
        }
      }
      if (!answer.trim()) answer = '（没有返回内容）';
      chatHistory.push({ role: 'assistant', content: answer.trim() });
      saveChat();
      renderChat();
      await loadAssets();
      const newNames = assets.map((s) => s.name).filter((n) => !prevNames.includes(n));
      if (newNames.length) {
        await openAsset(newNames[newNames.length - 1]);
      } else if (selectedAsset && assets.some((s) => s.name === selectedAsset)) {
        await openAsset(selectedAsset);
      } else if (!editingNew) {
        renderAssetList();
      }
    } catch (err) {
      answer += `\n\n[请求失败] ${err.message}`;
      chatHistory.push({ role: 'assistant', content: answer.trim() });
      saveChat();
      renderChat();
    } finally {
      assetChatStreaming = false;
      btn.disabled = false;
      input.focus();
    }
  }

  $('#asset-tabs').addEventListener('click', (e) => {
    const tab = e.target.closest('[data-asset-type]');
    if (tab) switchAssetType(tab.dataset.assetType);
  });
  $('#skill-search').addEventListener('input', renderAssetList);
  $('#skills-list').addEventListener('click', (e) => {
    const item = e.target.closest('[data-asset]');
    if (item) openAsset(item.dataset.asset);
  });
  $('#skill-new').addEventListener('click', startNewAsset);
  $('#skill-reload').addEventListener('click', () => {
    if (selectedAsset) openAsset(selectedAsset);
    else loadAssets();
  });
  $('#skill-save').addEventListener('click', saveAsset);
  $('#skill-delete').addEventListener('click', deleteAsset);
  $('#skill-import').addEventListener('click', () => toggleImport());
  $('#skill-import-cancel').addEventListener('click', () => toggleImport(false));
  $('#skill-import-submit').addEventListener('click', submitImport);
  $('#skill-import-file-btn').addEventListener('click', () => $('#skill-import-file').click());
  $('#skill-import-file').addEventListener('change', async (e) => {
    const file = e.target.files && e.target.files[0];
    if (!file) return;
    $('#skill-import-content').value = await file.text();
    if (!$('#skill-import-name').value.trim()) {
      $('#skill-import-name').value = file.name.replace(/\.(md|markdown|txt)$/i, '');
    }
    e.target.value = '';
  });
  $('#skill-chat-send').addEventListener('click', sendAssetChat);
  $('#skill-chat-input').addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      e.preventDefault();
      sendAssetChat();
    }
  });
  $('#skill-chat-clear').addEventListener('click', () => {
    chatHistory = [];
    saveChat();
    renderChat();
  });

  tokenInput.addEventListener('change', () => {
    localStorage.setItem('nb.adminToken', tokenInput.value.trim());
    load();
    loadAssets();
  });
  $('#refresh').addEventListener('click', load);

  // ------------------------------------------------------- agent model

  let modelPresets = [];
  let modelData = null;

  function setModelStatus(message, cls = '') {
    const el = $('#model-status');
    if (!el) return;
    el.textContent = message || '';
    el.className = 'muted ' + cls;
  }

  function activeProviderKey(data) {
    const presets = data.presets || [];
    let key = data.provider || '';
    if ((data.source === 'local' || data.source === 'mock' && !data.enabled) && !data.enabled) {
      key = presets.some((p) => p.key === 'deepseek') ? 'deepseek' : (presets[0]?.key || 'custom');
    } else if (!presets.some((p) => p.key === key)) {
      key = (data.base_url && 'custom') || presets[0]?.key || 'custom';
    }
    return key;
  }

  function fillModelPreset(providerKey, force = false) {
    const preset = modelPresets.find((p) => p.key === providerKey) || {};
    const baseEl = $('#model-base-url');
    const modelEl = $('#model-model');
    const keyEl = $('#model-api-key');
    if (force || !baseEl.value.trim()) baseEl.value = preset.base_url || '';
    if (force || !modelEl.value.trim()) modelEl.value = preset.default_model || '';
    if (providerKey === 'mock') {
      baseEl.value = '';
      modelEl.value = '';
      keyEl.value = '';
    }
    const disabled = providerKey === 'mock';
    [baseEl, modelEl, keyEl].forEach((el) => { el.disabled = disabled; });
    const presetHasKey = providerKey === 'mock'
      ? false
      : (preset.has_key || (modelData && modelData.provider === providerKey && modelData.has_api_key));
    const keyName = preset.env_key || 'API Key';
    keyEl.placeholder = disabled
      ? '强制离线模式不需要 Key'
      : (presetHasKey
        ? `已配置 ${keyName} · 留空保持不变`
        : `填写 API Key${preset.env_key ? `（将写入 .env 的 ${preset.env_key}）` : ''}`);
  }

  async function loadModelConfig() {
    try {
      const data = await api('/api/admin/model');
      modelData = data;
      modelPresets = data.presets || [];
      const select = $('#model-provider');
      const current = select.value;
      select.innerHTML = modelPresets.map((p) =>
        `<option value="${esc(p.key)}">${esc(p.label)}</option>`).join('');
      const key = activeProviderKey(data);
      select.value = key;
      if (select.value !== key) select.value = current || modelPresets[0]?.key || 'custom';
      $('#model-base-url').value = data.base_url || '';
      $('#model-model').value = data.model || '';
      $('#model-temperature').value = data.temperature != null ? data.temperature : 0.7;
      $('#model-api-key').value = '';
      fillModelPreset(select.value, !data.enabled);
      const sourceLabel = {
        env: '.env / 环境变量', mock: '强制离线', local: '未配置（本地演示引擎）',
      }[data.source] || data.source || '未知';
      const active = data.enabled
        ? `${data.provider_label} · ${data.model}（来源：${sourceLabel}）`
        : `未启用（来源：${sourceLabel}）`;
      $('#model-active').textContent = `当前生效：${active} · 配置文件：${data.config_path || '—'}`;
      const envText = data.env_files && data.env_files.length
        ? `已读取配置来源：${data.env_files.join('、')}。`
        : '未读取到 .env。';
      $('#model-note').textContent =
        `页面保存会直接写入项目根目录 .env（环境变量与密钥统一收口）：NOVELBUDDY_PROVIDER / NOVELBUDDY_BASE_URL / NOVELBUDDY_MODEL / NOVELBUDDY_TEMPERATURE，Key 写入对应服务商变量（如 GEMINI_API_KEY、DEEPSEEK_API_KEY；自定义端点写 NOVELBUDDY_API_KEY）。${envText} 点「清除页面选择」会移除 NOVELBUDDY_PROVIDER，按 .env 现有配置自动识别。深度模式依赖模型支持工具调用（function calling）；如果所选模型或网关不支持 tools（部分 Gemini 模型会忽略 tools 参数），深度模式只能聊天，无法检索知识库、读取故事卡或提交改稿，请换用支持工具调用的模型。`;
      setModelStatus(data.enabled ? '模型已启用' : '当前未启用模型', data.enabled ? 'ok' : '');
    } catch (err) {
      setModelStatus(`加载模型配置失败：${err.message}`, 'err');
    }
  }

  async function saveModelConfig() {
    const btn = $('#model-save');
    btn.disabled = true;
    setModelStatus('保存中…');
    try {
      const payload = {
        provider: $('#model-provider').value,
        api_key: $('#model-api-key').value.trim(),
        base_url: $('#model-base-url').value.trim(),
        model: $('#model-model').value.trim(),
        temperature: Number($('#model-temperature').value || 0.7),
      };
      const data = await api('/api/admin/model', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      modelData = data;
      const select = $('#model-provider');
      if (data.presets) {
        modelPresets = data.presets;
        select.innerHTML = modelPresets.map((p) =>
          `<option value="${esc(p.key)}">${esc(p.label)}</option>`).join('');
      }
      select.value = data.provider;
      $('#model-api-key').value = '';
      await loadModelConfig();
      setModelStatus(data.enabled
        ? `已保存并生效：${data.provider_label} · ${data.model}`
        : '已保存（当前为离线模式）', 'ok');
    } catch (err) {
      setModelStatus(`保存失败：${err.message}`, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function testModelConfig() {
    const btn = $('#model-test');
    btn.disabled = true;
    setModelStatus('正在测试连接…');
    try {
      const data = await api('/api/admin/model/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}',
      });
      if (data.ok) {
        setModelStatus(`连接成功：${data.provider_label || ''} · ${data.model || ''} · ${data.latency_ms}ms · 回复：${data.reply || 'OK'}`, 'ok');
      } else {
        setModelStatus(`连接失败：${data.error || '未知错误'}`, 'err');
      }
    } catch (err) {
      setModelStatus(`测试失败：${err.message}`, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function clearModelConfig() {
    if (!window.confirm('确定清除页面保存的模型选择（移除 .env 中的 NOVELBUDDY_PROVIDER），改为按 .env 自动识别吗？')) return;
    const btn = $('#model-clear');
    btn.disabled = true;
    try {
      await api('/api/admin/model', { method: 'DELETE' });
      await loadModelConfig();
      setModelStatus('已清除页面选择，当前按 .env 自动识别', 'ok');
    } catch (err) {
      setModelStatus(`清除失败：${err.message}`, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  $('#model-provider').addEventListener('change', () => {
    fillModelPreset($('#model-provider').value, true);
  });
  $('#model-save').addEventListener('click', saveModelConfig);
  $('#model-test').addEventListener('click', testModelConfig);
  $('#model-clear').addEventListener('click', clearModelConfig);

  applyConfigToUi();
  load();
  loadModelConfig();
  loadAssets();
  renderChat();
  fetch('/api/health').then((r) => r.json()).then((h) => {
    const rt = h.runtime || {};
    $('#skill-chat-mode').textContent = rt.model_enabled
      ? `模型：${rt.provider_label || ''} ${rt.model || ''}`.trim()
      : '本地模式（未配置模型）';
  }).catch(() => {});
  setInterval(load, 30000);
})();
