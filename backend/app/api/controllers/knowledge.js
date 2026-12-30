'use strict';
(() => {
  let docs = [], selection = new Set(), pending = null, current = null;
  let active = false, timer, config, previewing = false;
  const node = (tag, text, cls = '') => {
    const x = document.createElement(tag);
    x.textContent = text;
    x.className = cls;
    return x;
  };
  const date = value => value ? new Date(value).toLocaleDateString(undefined,
      {year:'numeric', month:'short', day:'numeric'}) : 'Never';
  const effect = {approve:'Approve & embed', reject:'Reject', renew:'Renew expiry', retry:'Retry failed approvals'};
  const error = message => {
    const box = document.querySelector('#confirmBox[open] .fail') ||
                document.querySelector('#preview[open] .fail') || el('error');
    box.textContent = message;
    if (message) box.scrollIntoView({block:'nearest'});
  };
  const attempt = fn => async event => {
    event?.preventDefault();
    error('');
    try { await fn(event); } catch (e) { error(e.message === 'Failed to fetch' ?
      'Connection lost. Check the backend and refresh to see the latest progress.' : e.message); }
  };
  async function request(path, payload) {
    const r = await fetch('/admin/knowledge/' + path, {
      method: payload ? 'POST' : 'GET', headers: headers(), body: JSON.stringify(payload),
      cache: 'no-store'
    });
    const result = await r.json().catch(() => ({}));
    if (r.status === 403) {
      adminKey = '';
      clearTimeout(timer);
      document.querySelectorAll('dialog[open]').forEach(d => d.close());
      el('workspace').hidden = el('logout').hidden = true;
      el('intro').hidden = false;
      throw Error('Access denied. Check ADMIN_API_KEY and reconnect.');
    }
    if (!r.ok) {
      if (Array.isArray(result.detail)) throw Error(result.detail.map(field => {
        const label = field.loc.slice(1).filter(x => x !== 'edit').join(' · ').replaceAll('_',' ');
        return label === 'category' ? 'Category must use 2–50 lowercase letters or underscores.' :
          label + ' — ' + field.msg;
      }).join('\n'));
      throw Error(result.detail || 'Request failed (HTTP ' + r.status + '). Refresh and retry.');
    }
    return result;
  }

  function switchView(library) {
    el('library').hidden = !library;
    el('chat').hidden = library;
    el('libraryTab').setAttribute('aria-pressed', library);
    el('chatTab').setAttribute('aria-pressed', !library);
  }
  el('chatTab').onclick = () => switchView(false);
  el('libraryTab').onclick = () => switchView(true);
  switchView(true);
  el('logout').onclick = () => { adminKey=''; el('key').value=''; location.reload(); };
  el('login').onsubmit = attempt(async () => {
    adminKey = el('key').value.trim();
    el('key').value = '';
    const connect = el('login').querySelector('button');
    connect.disabled = true;
    try { await load(); }
    catch (e) { adminKey = ''; throw e; }
    finally { connect.disabled = false; }
  });
  async function health() {
    const r = await fetch('/health/ready', {cache:'no-store'});
    const data = await r.json();
    el('health').className = r.ok && config.enabled ? 'ok' : 'issue';
    el('health').textContent = !config.enabled ? 'Knowledge disabled' : r.ok ? 'Agent ready' : 'Action needed';
    el('healthNote').textContent = data.detail || (config.enabled ? '' :
        'Set KNOWLEDGE_ENABLED=true and restart after approval to enable search.');
  }
  async function load() {
    config = await request('dashboard');
    docs = config.documents;
    el('intro').hidden = true;
    el('workspace').hidden = el('logout').hidden = false;
    el('reviewer').value ||= config.reviewer;
    el('period').options[0].text = 'Default · ' + config.days + ' days';
    el('policy').textContent = 'Validity applies to approvals and renewals. Rates, fees and time-sensitive terms expire in ' +
       config.sensitive_days + ' days even when you choose Never expires.';
    const metrics = {Total:docs.length, Pending:docs.filter(isPending).length,
        Approved:docs.filter(d => d.status === 'approved').length,
        Embedded:docs.filter(d => d.embedded).length, Failed:docs.filter(d => d.failure).length};
    el('metrics').replaceChildren(...Object.entries(metrics).map(([label, count]) => {
      const card = node('div', label, label === 'Failed' && count ? 'failure' : '');
      card.append(node('b', count));
      return card;
    }));
    renderJob(config.job);
    render();
    await health();
  }
  el('reload').onclick = attempt(load);
  function isPending(d) { return d.status === 'pending_review'; }
  function eligible(d) { return isPending(d) && !d.warning && !d.failure; }
  function filtered() {
    const q = el('filter').value.trim().toLowerCase(), state = el('state').value;
    return docs.filter(d =>
      (!state || d.status === state || (state==='eligible' && eligible(d)) ||
       (state==='failed' && d.failure) || (state==='warning' && d.warning)) &&
      [d.title,d.id,d.category,d.source_url].join(' ').toLowerCase().includes(q));
  }
  function controls() {
    const list = filtered(), count = list.filter(d => selection.has(d.id)).length;
    el('toggle').checked = count > 0 && count === list.length;
    el('toggle').indeterminate = count > 0 && count < list.length;
    el('selected').textContent = selection.size + ' selected';
    for (const name of ['approve','reject','renew']) el(name).disabled = active || !selection.size;
    el('all').disabled = active || !list.some(eligible);
    el('retry').disabled = active || !list.some(d => d.failure);
    el('quick').disabled = active;
  }
  function render() {
    const list = filtered(), rows = [];
    for (const d of list) {
      const tr = document.createElement('tr');
      const cell = text => { const td=node('td',text); tr.append(td); return td; };
      const box = document.createElement('input');
      box.type='checkbox';
      box.checked = selection.has(d.id);
      box.setAttribute('aria-label', 'Select document ' + d.id);
      box.onchange = () => { box.checked ? selection.add(d.id) : selection.delete(d.id); controls(); };
      cell('').append(box);
      const title = cell('');
      title.append(node('b', d.title),node('small','#' + d.id + ' · v' + d.version));
      if (d.warning) title.append(node('small', d.warning, 'flag'));
      if (d.failure) title.append(node('small', d.failure, 'fail'));
      if (d.sensitive) title.append(node('small','Short validity', 'flag'));
      cell(d.category.replaceAll('_',' '));
      cell('').append(node('span',isPending(d) ? 'Pending' : d.status, 'badge '+d.status));
      cell(d.embedded ? 'Yes' : d.failure ? 'Failed' : '—');
      cell(d.expires || d.status === 'approved' ? date(d.expires) : '—');
      const button = node('button','Preview');
      button.onclick = attempt(() => preview(d));
      cell('').append(button);
      rows.push(tr);
    }
    el('docs').replaceChildren(...rows);
    el('matches').textContent = list.length + ' of ' + docs.length +
       ' documents. Select All, Approve All Eligible and Retry Failed apply to matching rows. Selections persist across filters.';
    controls();
  }
  el('filter').oninput = el('state').onchange = render;
  function choose(on) {
    filtered().forEach(d => on ? selection.add(d.id) : selection.delete(d.id));
    render();
  }
  el('selectAll').onclick = () => choose(true);
  el('toggle').onchange = () => choose(el('toggle').checked);
  el('clear').onclick = () => {selection.clear(); render();};

  async function preview(row) {
    const d = await request('documents/'+row.id);
    current = d;
    const failed = d.metadata.approval_failure;
    el('title').textContent = d.title;
    el('url').textContent = d.source_url;
    el('warnings').textContent = [row.warning, row.failure, ...(d.metadata.review || [])].filter(Boolean).join(' · ');
    el('category').value = failed?.edit?.category || d.category;
    el('draft').value = failed?.edit?.approved_text ?? d.metadata.approved_text ?? d.draft;
    el('branches').value = JSON.stringify(failed?.edit?.branches || []);
    el('singlePeriod').innerHTML = el('period').innerHTML;
    el('singlePeriod').value = failed?.period || el('period').value;
    const editable = d.approval_status === 'pending_review';
    el('draft').readOnly = el('category').readOnly = !editable;
    el('advanced').hidden = el('quick').hidden = !editable;
    el('singlePeriod').parentNode.hidden = !editable;
    el('preview').querySelector('.fail').textContent = '';
    el('preview').showModal();
  }
  document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => b.closest('dialog').close());
  el('quick').onclick = attempt(async () => {
    let branches;
    try { branches = JSON.parse(el('branches').value.trim() || '[]'); }
    catch { throw Error('Check the branch records JSON or leave it empty.'); }
    const approved_text = el('draft').value.trim();
    if (approved_text.length < 10 || approved_text.length > 60000)
        throw Error('Provide between 10 and 60,000 characters of text.');
    await prepare('approve', [current.id], {branches, approved_text, category:el('category').value.trim()});
  });
  for (const name of ['approve','reject','renew']) {
    el(name).onclick = attempt(() => prepare(name,[...selection]));
  }
  el('all').onclick = attempt(() => prepare('approve',filtered().filter(eligible).map(d=>d.id)));
  el('retry').onclick = attempt(() => prepare('retry',filtered().filter(d=>d.failure).map(d=>d.id)));

  async function prepare(action, ids, edit) {
    if (previewing || active) return;
    previewing = true;
    try {
      pending = {action,document_ids:ids, reviewer:el('reviewer').value.trim() || config.reviewer,
         period:el(edit ? 'singlePeriod' : 'period').value, edit};
      const result = await request('bulk-preview', pending);
      const count = result.total-result.skipped;
      el('questionTitle').textContent = effect[action] + ' · ' + count;
      el('confirmText').textContent = pending.reviewer + ' · ' + result.total + ' requested · ' + result.skipped + ' skipped';
      el('plan').replaceChildren(...result.items.map(d => node('div', '#' + d.id + ' ' + d.title +
        (d.message ? '\nSkipped — ' + d.message : action==='reject' ? '' :
        '\nExpiry — ' + date(d.expires) + (d.notice ? ' · '+d.notice : '')),d.message ? 'warn' : '')));
      el('disclosure').textContent = action==='reject' ? 'Reject these pending documents?' :
        'Confirm you checked the content, dates, rates and conflicts for the listed documents.' +
        (action==='renew' ? ' This updates validity without re-embedding.' :
        ' Approved text goes to Gemini for embedding and may incur charges. Successful approvals go live immediately.');
      el('confirm').disabled = !count;
      el('confirm').textContent = effect[action];
      el('confirmBox').querySelector('.fail').textContent='';
      el('confirmBox').showModal();
    } finally { previewing = false; }
  }
  el('confirm').onclick = attempt(async () => {
    el('confirm').disabled = true;
    try {
      const job = await request('bulk-jobs', {...pending,confirmed:true});
      el('confirmBox').close();
      el('preview').close();
      selection.clear();
      renderJob(job);
      render();
      el('job').scrollIntoView({block:'nearest'});
      if (!job.running) await load();
    } finally { el('confirm').disabled = false; }
  });
  function renderJob(job) {
    clearTimeout(timer);
    active = Boolean(job?.running);
    el('job').hidden = !job;
    if (!job) return;
    const done = job.successful + job.skipped + job.failed;
    el('jobTitle').textContent = effect[job.action] + ' · ' + (active ? 'Processing' : 'Finished');
    el('jobCounts').textContent = done + '/' + job.total + ' · ' + job.successful + ' successful · ' +
        job.failed + ' failed · ' + job.skipped + ' skipped';
    el('bar').max = job.total;
    el('bar').value = done;
    el('jobResults').replaceChildren(...job.items.map(d => node('div',
      '#' + d.id + ' ' + d.title + ' — ' + d.status + (d.message ? ' · '+d.message : ''),
      d.status==='failed' ? 'fail' : '')));
    if (active) timer = setTimeout(attempt(async () => {
      const report = await request('bulk-jobs/latest');
      if (report?.running) {
        renderJob(report);
        if (report.successful !== job.successful) await health();
      } else await load();
    }), 1100);
  }
  el('finder').onsubmit = attempt(async () => {
    el('hits').textContent = 'Searching…';
    try {
      const results = await request('search',{query:el('query').value});
      el('hits').replaceChildren(...results.map(d => node('div',
        '#' + d.document_id + ' · ' + d.category + ' · ' + d.source_url + '\n' + d.content)));
      if (!results.length) el('hits').textContent = 'No matching approved content.';
    } catch (e) { el('hits').textContent = e.message; }
  });
  for (const name of ['jobs','sources','ingest','refresh','reindex']) {
    const b = node('button',name[0].toUpperCase()+name.slice(1));
    b.onclick = attempt(async () => {
      const run = ['ingest','refresh','reindex'].includes(name);
      if (run && !window.confirm('Start ' + name + '? Reindexing uses Gemini and may incur charges.')) return;
      el('output').textContent = JSON.stringify(await request(name,run?{}:undefined),null,2);
    });
    el('controls').append(b);
  }
})();
