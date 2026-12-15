"""审计页面（单文件 HTML）：本地服务直接返回给浏览器或 EDA 扩展的 iframe。

页面自带上传、分级筛选、位号搜索、导出，全部在前端完成；后端只提供 /api/audit。
"""

PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>EasyBOM 审计台</title>
<style>
  :root{
    --bg:#f5f6f8; --card:#fff; --line:#e5e7eb; --text:#1f2328; --muted:#6b7280;
    --accent:#1668dc; --error:#d4380d; --error-bg:#fff1f0;
    --warn:#ad6800; --warn-bg:#fffbe6; --info:#595959; --info-bg:#f5f5f5;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--text);
       font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
  header{background:#fff;border-bottom:1px solid var(--line);padding:14px 22px;
         display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
  header h1{font-size:17px;margin:0;font-weight:600}
  header .meta{color:var(--muted);font-size:12px}
  main{padding:18px 22px 40px;max-width:1180px;margin:0 auto}
  .card{background:var(--card);border:1px solid var(--line);border-radius:10px;
        padding:16px 18px;margin-bottom:14px}
  #drop{border:1.5px dashed #c8ccd4;border-radius:10px;padding:26px;text-align:center;
        color:var(--muted);cursor:pointer;transition:.15s}
  #drop.hover{border-color:var(--accent);background:#f0f6ff;color:var(--accent)}
  #drop b{color:var(--text)}
  .row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
  .grow{flex:1}
  button{border:1px solid var(--line);background:#fff;border-radius:8px;padding:6px 12px;
         font:inherit;cursor:pointer}
  button:hover{border-color:#c8ccd4}
  button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
  button.primary:hover{filter:brightness(1.06)}
  input[type=text]{border:1px solid var(--line);border-radius:8px;padding:6px 10px;
                   font:inherit;min-width:220px}
  textarea{width:100%;min-height:96px;border:1px solid var(--line);border-radius:8px;
           padding:10px;font:12px/1.5 ui-monospace,Consolas,monospace;resize:vertical}
  .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:14px}
  .stat{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px 16px}
  .stat .k{color:var(--muted);font-size:12px}
  .stat .v{font-size:24px;font-weight:600;margin-top:2px}
  .stat.err .v{color:var(--error)} .stat.warn .v{color:var(--warn)} .stat.info .v{color:var(--info)}
  .tabs{display:flex;gap:6px;margin-bottom:-1px}
  .tab{padding:8px 14px;border:1px solid transparent;border-bottom:none;border-radius:8px 8px 0 0;
       cursor:pointer;color:var(--muted)}
  .tab.on{background:#fff;border-color:var(--line);color:var(--text);font-weight:600}
  .panel{background:#fff;border:1px solid var(--line);border-radius:0 10px 10px 10px;padding:0}
  .filters{display:flex;gap:8px;align-items:center;padding:12px 14px;border-bottom:1px solid var(--line);
           flex-wrap:wrap}
  .chip{border:1px solid var(--line);border-radius:999px;padding:3px 11px;cursor:pointer;font-size:12px;
        background:#fff;color:var(--muted)}
  .chip.on{background:#eef4ff;border-color:#bcd4ff;color:var(--accent);font-weight:600}
  .chip.e.on{background:var(--error-bg);border-color:#ffbb96;color:var(--error)}
  .chip.w.on{background:var(--warn-bg);border-color:#ffe58f;color:var(--warn)}
  .chip.i.on{background:var(--info-bg);border-color:#d9d9d9;color:var(--info)}
  table{width:100%;border-collapse:collapse}
  th,td{text-align:left;padding:8px 14px;border-bottom:1px solid #f0f1f3;vertical-align:top}
  th{background:#fafbfc;color:var(--muted);font-weight:600;font-size:12px;position:sticky;top:0}
  tr.group{cursor:pointer;background:#fafbfc}
  tr.group:hover{background:#f4f6f8}
  tr.group td{font-weight:600}
  tr.child td:first-child{padding-left:30px;color:var(--muted)}
  .badge{display:inline-block;border-radius:999px;padding:1px 8px;font-size:12px;font-weight:600}
  .badge.Error{background:var(--error-bg);color:var(--error)}
  .badge.Warning{background:var(--warn-bg);color:var(--warn)}
  .badge.Info{background:var(--info-bg);color:var(--info)}
  code,.mono{font-family:ui-monospace,Consolas,monospace;font-size:12.5px}
  .muted{color:var(--muted)}
  .empty{padding:26px;text-align:center;color:var(--muted)}
  .ai{padding:16px 18px;line-height:1.7}
  .ai table{margin:10px 0;border:1px solid var(--line)}
  .ai h3{margin:14px 0 6px;font-size:14px}
  #toast{position:fixed;right:18px;bottom:18px;background:#1f2328;color:#fff;padding:10px 14px;
         border-radius:8px;opacity:0;transition:.2s;font-size:13px;max-width:60vw}
  #toast.on{opacity:.95}
  .foot{color:var(--muted);font-size:12px;margin-top:10px}
  @media (max-width:760px){.stats{grid-template-columns:repeat(2,1fr)}}
</style>
</head>
<body>
<header>
  <h1>EasyBOM 审计台</h1>
  <span class="meta">v__VERSION__ · 规则集 __RULESET__ · 本地服务 127.0.0.1</span>
</header>
<main>
  <div class="card">
    <div id="drop">
      <b>把 BOM 拖到这里</b>，或点击选择文件（CSV / XLSX，多 sheet 自动合并）
      <div class="foot">文件只发到本机服务 127.0.0.1，不上传外网</div>
    </div>
    <input id="file" type="file" accept=".csv,.xlsx,.xls" hidden>
    <div class="row" style="margin-top:12px">
      <label class="muted"><input id="useai" type="checkbox"> 启用大模型复核（需服务端已配置密钥）</label>
      <span class="grow"></span>
      <button id="togglePaste">粘贴 BOM 文本</button>
    </div>
    <div id="pasteBox" style="display:none;margin-top:12px">
      <textarea id="paste" placeholder="从 EDA 导出的 BOM（Tab 或逗号分隔，含表头）粘贴到这里"></textarea>
      <div class="row" style="margin-top:8px">
        <button class="primary" id="runPaste">审计这段 BOM</button>
      </div>
    </div>
  </div>

  <div id="result" style="display:none">
    <div class="stats">
      <div class="stat"><div class="k">物料行</div><div class="v" id="s-items">0</div></div>
      <div class="stat err"><div class="k">Error</div><div class="v" id="s-error">0</div></div>
      <div class="stat warn"><div class="k">Warning</div><div class="v" id="s-warning">0</div></div>
      <div class="stat info"><div class="k">Info</div><div class="v" id="s-info">0</div></div>
    </div>

    <div class="tabs">
      <div class="tab on" data-tab="issues">问题清单</div>
      <div class="tab" data-tab="items">物料明细</div>
      <div class="tab" data-tab="ai">AI 复核</div>
    </div>
    <div class="panel">
      <div class="filters" id="filters">
        <span class="chip e on" data-level="ALL">全部</span>
        <span class="chip e" data-level="Error">Error</span>
        <span class="chip w" data-level="Warning">Warning</span>
        <span class="chip i" data-level="Info">Info</span>
        <input type="text" id="q" placeholder="搜位号 / 规则 / 说明，例如 R3">
        <span class="grow"></span>
        <button id="expCsv">导出 CSV</button>
        <button id="expMd">导出 Markdown</button>
      </div>
      <div id="view"></div>
    </div>
    <div class="foot" id="srcLine"></div>
  </div>
</main>
<div id="toast"></div>

<script>
const S = { data:null, level:'ALL', q:'', tab:'issues', collapsed:new Set() };
const $ = (id) => document.getElementById(id);

function toast(msg){
  const t = $('toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(t._h); t._h = setTimeout(()=>t.classList.remove('on'), 2600);
}
function esc(s){
  return String(s==null?'':s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

/* ---------- 发起审计 ---------- */
async function runFile(file){
  const ai = $('useai').checked ? '&ai=1' : '';
  const url = '/api/audit-file?name=' + encodeURIComponent(file.name) + ai;
  const resp = await fetch(url, {method:'POST', body: await file.arrayBuffer()});
  await handle(resp);
}
async function runText(text, name){
  const ai = $('useai').checked;
  const resp = await fetch('/api/audit', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({bomText:text, name:name||'粘贴的BOM', useAi:ai})
  });
  await handle(resp);
}
async function handle(resp){
  let data;
  try { data = await resp.json(); } catch(e){ toast('服务返回异常'); return; }
  if(!resp.ok || data.error){ toast('审计失败：' + (data.error||resp.status)); return; }
  apply(data);
}
/* 把一份审计结果铺到界面上：在线调用与静态快照共用这一段 */
function apply(data){
  S.data = data; S.collapsed.clear();
  $('s-items').textContent = data.counts.items;
  $('s-error').textContent = data.counts.Error;
  $('s-warning').textContent = data.counts.Warning;
  $('s-info').textContent = data.counts.Info;
  $('srcLine').textContent = '来源：' + data.source + ' · 规则集 ' + data.ruleset
      + ' · ' + data.generatedAt + (data.ai && data.ai.available ? ' · 模型 ' + data.ai.provider : ' · 未调用模型');
  $('result').style.display = 'block';
  render();
}

/* ---------- 渲染 ---------- */
function groups(){
  const out = [], idx = new Map();
  for(const it of (S.data.issues||[])){
    let g = idx.get(it.rule);
    if(!g){ g = {rule:it.rule, title:it.ruleTitle, level:it.level, rows:[]}; idx.set(it.rule, g); out.push(g); }
    g.rows.push(it);
  }
  return out;
}
function match(it){
  if(S.level !== 'ALL' && it.level !== S.level) return false;
  const q = S.q.trim().toLowerCase();
  if(!q) return true;
  return (it.designators.join(' ') + ' ' + it.ruleTitle + ' ' + it.message + ' ' + it.suggestion)
      .toLowerCase().includes(q);
}
function render(){
  if(!S.data) return;
  if(S.tab === 'issues') renderIssues();
  else if(S.tab === 'items') renderItems();
  else renderAi();
}
function renderIssues(){
  const gs = groups().map(g => ({...g, rows:g.rows.filter(match)})).filter(g => g.rows.length);
  if(!gs.length){
    $('view').innerHTML = '<div class="empty">没有匹配的问题。' +
      (S.data.counts.Error + S.data.counts.Warning + S.data.counts.Info === 0 ? '这块板子很干净。' : '') + '</div>';
    return;
  }
  let html = '<table><thead><tr><th style="width:130px">规则</th><th style="width:90px">位号</th>' +
             '<th>问题</th><th style="width:260px">建议</th></tr></thead><tbody>';
  for(const g of gs){
    const open = !S.collapsed.has(g.rule);
    html += '<tr class="group" data-rule="' + esc(g.rule) + '"><td colspan="4">' +
      '<span class="badge ' + g.level + '">' + g.level + '</span> <code>' + esc(g.title) + '</code>' +
      ' <span class="muted">（' + g.rows.length + ' 条）</span> ' + (open?'▾':'▸') + '</td></tr>';
    if(open) for(const r of g.rows){
      html += '<tr class="child"><td></td>' +
        '<td class="mono">' + esc(r.designators.join(', ')) + '</td>' +
        '<td>' + esc(r.message) + (r.row ? ' <span class="muted">· 行 ' + r.row + '</span>' : '') + '</td>' +
        '<td class="muted">' + esc(r.suggestion || r.action || '') + '</td></tr>';
    }
  }
  html += '</tbody></table>';
  $('view').innerHTML = html;
  $('view').querySelectorAll('tr.group').forEach(tr => tr.onclick = () => {
    const rule = tr.dataset.rule;
    S.collapsed.has(rule) ? S.collapsed.delete(rule) : S.collapsed.add(rule);
    renderIssues();
  });
}
function renderItems(){
  const q = S.q.trim().toLowerCase();
  const rows = (S.data.items||[]).filter(it => !q ||
      (it.designators + ' ' + it.comment + ' ' + it.footprint + ' ' + it.mpn).toLowerCase().includes(q));
  if(!rows.length){ $('view').innerHTML = '<div class="empty">没有匹配的物料。</div>'; return; }
  let html = '<table><thead><tr><th style="width:150px">位号</th><th style="width:70px">数量</th>' +
             '<th>备注 / 值</th><th style="width:130px">封装</th><th style="width:110px">分类</th>' +
             '<th style="width:150px">制造商料号</th></tr></thead><tbody>';
  for(const it of rows){
    html += '<tr><td class="mono">' + esc(it.designators) + '</td><td>' + esc(it.quantity==null?'':it.quantity) + '</td>' +
      '<td>' + esc(it.comment) + '</td><td class="mono">' + esc(it.footprint) + '</td>' +
      '<td class="muted">' + esc(it.category) + '</td><td class="mono muted">' + esc(it.mpn) + '</td></tr>';
  }
  $('view').innerHTML = html + '</tbody></table>';
}
function mdToHtml(md){
  const lines = String(md||'').split(/\\r?\\n/);
  const out = [];
  let tbl = [];
  const flush = () => {
    if(!tbl.length) return;
    const rows = tbl.filter(l => !/^\\|?[\\s:-]+\\|?$/.test(l)).map(l => l.replace(/^\\|/,'').replace(/\\|$/,'').split('|').map(c=>c.trim()));
    let t = '<table>';
    rows.forEach((r,i) => { t += '<tr>' + r.map(c => i? '<td>'+esc(c)+'</td>' : '<th>'+esc(c)+'</th>').join('') + '</tr>'; });
    out.push(t + '</table>'); tbl = [];
  };
  for(const raw of lines){
    const line = raw.trim();
    if(line.startsWith('|')){ tbl.push(line); continue; }
    flush();
    if(!line) continue;
    if(line.startsWith('#')) out.push('<h3>' + esc(line.replace(/^#+/,'').trim()) + '</h3>');
    else if(line.startsWith('- ') || line.startsWith('* ')) out.push('<div>· ' + esc(line.slice(2)) + '</div>');
    else out.push('<p>' + esc(line) + '</p>');
  }
  flush();
  return out.join('');
}
function renderAi(){
  const ai = S.data.ai;
  if(!ai || !ai.summary){ $('view').innerHTML = '<div class="empty">未获取模型复核输出。</div>'; return; }
  const note = ai.available ? '' : '<div class="foot">当前为本地规则摘要（未配置模型或调用失败）。</div>';
  $('view').innerHTML = '<div class="ai">' + mdToHtml(ai.summary) + note + '</div>';
}

/* ---------- 导出 ---------- */
function download(name, text, mime){
  const blob = new Blob([text], {type: mime || 'text/plain;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href), 1500);
}
function csvCell(v){ const s = String(v==null?'':v); return /[",\\n]/.test(s) ? '"' + s.replace(/"/g,'""') + '"' : s; }
$('expCsv').onclick = () => {
  if(!S.data){ toast('先做一次审计'); return; }
  const rows = [['级别','规则','位号','问题','建议','行号']];
  groups().forEach(g => g.rows.filter(match).forEach(r => rows.push([r.level, g.title, r.designators.join(' '), r.message, r.suggestion||r.action||'', r.row||''])));
  download('easybom-issues.csv', '\\ufeff' + rows.map(r => r.map(csvCell).join(',')).join('\\r\\n'), 'text/csv;charset=utf-8');
};
$('expMd').onclick = () => {
  if(!S.data){ toast('先做一次审计'); return; }
  const c = S.data.counts;
  let md = '# EasyBOM 审计摘要\\n\\n- 来源：' + S.data.source + '\\n- 物料行：' + c.items +
           '\\n- Error：' + c.Error + '，Warning：' + c.Warning + '，Info：' + c.Info +
           '\\n- 规则集：' + S.data.ruleset + '\\n- 生成时间：' + S.data.generatedAt + '\\n\\n' +
           '| 级别 | 规则 | 条数 | 位号 |\\n|---|---|---|---|\\n';
  groups().forEach(g => { const rs = g.rows.filter(match); if(rs.length) md += '| ' + g.level + ' | ' + g.title + ' | ' + rs.length + ' | ' + rs.map(r=>r.designators.join(' ')).join(' ') + ' |\\n'; });
  download('easybom-summary.md', md, 'text/markdown;charset=utf-8');
};

/* ---------- 交互 ---------- */
$('drop').onclick = () => $('file').click();
$('file').onchange = (e) => { if(e.target.files[0]) runFile(e.target.files[0]); };
['dragenter','dragover'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.add('hover'); }));
['dragleave','drop'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.remove('hover'); }));
$('drop').addEventListener('drop', e => { const f = e.dataTransfer.files[0]; if(f) runFile(f); });
$('togglePaste').onclick = () => { const b=$('pasteBox'); b.style.display = b.style.display==='none'?'block':'none'; };
$('runPaste').onclick = () => { const t=$('paste').value.trim(); if(!t){ toast('先粘贴 BOM 文本'); return; } runText(t, '粘贴的BOM'); };
document.querySelectorAll('.tab').forEach(t => t.onclick = () => {
  document.querySelectorAll('.tab').forEach(x => x.classList.remove('on'));
  t.classList.add('on'); S.tab = t.dataset.tab; render();
});
document.querySelectorAll('.chip').forEach(c => c.onclick = () => {
  document.querySelectorAll('.chip').forEach(x => x.classList.remove('on'));
  c.classList.add('on'); S.level = c.dataset.level; render();
});
$('q').oninput = (e) => { S.q = e.target.value; render(); };
/* 静态快照（easybom render 生成的文件）自带结果，打开即看，不必连服务 */
if(window.__EASY_DATA__) apply(window.__EASY_DATA__);
</script>
</body>
</html>
"""