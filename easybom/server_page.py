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
  /* 三档审计模式：一眼看出「花不花钱、要不要联网」，避免用户误以为默认在调模型 */
  .modes{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:14px}
  .mode{text-align:left;border:1px solid var(--line);background:#fff;border-radius:10px;
        padding:10px 12px;cursor:pointer;line-height:1.5}
  .mode b{display:block;font-size:13.5px}
  .mode span{color:var(--muted);font-size:12px}
  .mode.on{border-color:var(--accent);background:#f0f6ff;box-shadow:inset 0 0 0 1px var(--accent)}
  .mode.on b{color:var(--accent)}
  .airows{overflow:auto;max-height:520px}
  .airows table{min-width:900px}
  .promptbox{background:#fafbfc;border:1px solid var(--line);border-radius:8px;padding:10px;
             max-height:220px;overflow:auto;font:12px/1.5 ui-monospace,Consolas,monospace;
             white-space:pre-wrap;word-break:break-all}
  .orderbar{display:block;margin-top:12px;padding:12px 14px;background:#f7fbff;
            border:1px solid #d6e6ff;border-radius:10px}
  .orderbar .t{font-weight:600}
  .orderbar select{border:1px solid var(--line);border-radius:6px;padding:4px 8px;font:inherit;background:#fff}
  .ordertable{overflow:auto;max-height:240px;border:1px solid var(--line);border-radius:8px;background:#fff;margin:8px 0}
  .ordertable table{font-size:12.5px}
  .ordertable th,.ordertable td{padding:6px 10px;white-space:nowrap}
  .assistbar{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
  @media(max-width:900px){.assistbar{grid-template-columns:1fr}}
  .assistcard{padding:12px 14px;background:#fff;border:1px solid var(--line);border-radius:10px}
  .assistcard .t{font-weight:600}
  .assistcard input[type=text]{flex:1;min-width:140px}
  .fixlist{max-height:170px;overflow:auto;margin:6px 0;font-size:12.5px}
  .fixrow{display:flex;gap:6px;padding:3px 0;border-bottom:1px dashed #eef0f3}
  .fixrow:last-child{border-bottom:0}
  .fixkind{flex:none;padding:1px 6px;border-radius:5px;font-size:11px;border:1px solid var(--line)}
  .fixkind.auto{color:#166534;background:#f0fdf4;border-color:#bbf7d0}
  .fixkind.manual{color:#92400e;background:#fffbeb;border-color:#fde68a}
  .risknote{font-size:11px;color:#b45309}
  /* 供应链校验（立创商城实时查询）：默认关闭，勾上才联网；结果区顶部回显核对进度 */
  .supplybar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:12px;
             padding:9px 12px;border:1px dashed #c8ccd4;border-radius:8px;background:#fafbfc}
  .supplybar.on{border-style:solid;border-color:#bcd4ff;background:#f0f6ff}
  .supplybar label{display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:600}
  .supplyline{margin:-2px 0 14px;padding:9px 12px;border:1px solid #cfe0ff;background:#f7fbff;
              border-radius:8px;font-size:12.5px;color:#1f3b66}
  /* 生产文件一致性：BOM ↔ 坐标文件（CPL）按需上传，不阻塞原有审计流程 */
  .cplbox{margin:0 0 14px;padding:10px 12px;border:1px dashed #c8ccd4;border-radius:8px;background:#fff}
  .cplbox .cplout{margin-top:6px;font-size:12.5px}
  .cplbox table{width:100%;border-collapse:collapse;font-size:12.5px}
  .cplbox th,.cplbox td{padding:5px 8px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
  .pill{display:inline-block;border-radius:999px;padding:1px 9px;font-size:12px;
        background:#eef4ff;color:var(--accent);border:1px solid #cfe0ff}
  /* v0.6 采购料号参数交叉核对：本地参数目录上传 + 结果摘要/问题表/覆盖率/证据链 */
  .projectbox{margin:0 0 14px;padding:10px 12px;border:1px solid #dbeafe;border-radius:8px;background:#f8fbff}
  .projectbox.stale{border-color:#f59e0b;background:#fffbeb}
  .projectbox .pout{margin-top:6px;font-size:12.5px}
  .consbox{margin:0 0 14px;padding:10px 12px;border:1px solid #a7f3d0;border-radius:8px;background:#f6fffb}
  .consbox .cout{margin-top:8px;font-size:12.5px}
  .consbox table{width:100%;border-collapse:collapse;font-size:12.5px}
  .consbox th,.consbox td{padding:4px 7px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
  .consbox .st-PASS{color:#047857;font-weight:600}.consbox .st-REVIEW{color:#b45309;font-weight:600}
  .consbox .st-BLOCKED{color:#b91c1c;font-weight:600}.consbox .st-INCOMPLETE{color:#475569;font-weight:600}
  .consbox .cell-x{color:#b91c1c;font-weight:700}.consbox .cell-ok{color:#047857;font-weight:700}
  .consbox .cell-q{color:#b45309;font-weight:700}.consbox .cell-na{color:#94a3b8}
  .prebox{margin:0 0 14px;padding:12px 14px;border:1px solid #bfdbfe;border-radius:10px;background:linear-gradient(180deg,#f0f7ff,#fff)}
  .prebox .pout2{margin-top:8px;font-size:12.5px}
  .prebox table{width:100%;border-collapse:collapse;font-size:12.5px}
  .prebox th,.prebox td{padding:5px 8px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
  .prebox .st-PASS{color:#047857;font-weight:700}.prebox .st-REVIEW{color:#b45309;font-weight:700}
  .prebox .st-BLOCKED{color:#b91c1c;font-weight:700}.prebox .st-INCOMPLETE{color:#475569;font-weight:700}
  .verifybox{margin:0 0 14px;padding:10px 12px;border:1px dashed #c8ccd4;border-radius:8px;background:#fff}
  .verifybox .vout{margin-top:8px;font-size:12.5px}
  .verifybox table{width:100%;border-collapse:collapse;font-size:12.5px}
  .verifybox th,.verifybox td{padding:5px 8px;border-bottom:1px solid #eef0f3;text-align:left;vertical-align:top}
  .verifybox .evlink{color:var(--accent);background:none;border:0;padding:0;font:inherit;cursor:pointer;text-decoration:underline}
  .verifybox .vsum{margin:8px 0;line-height:1.9}
  .verifybox .evdetail{margin-top:8px;padding:8px 10px;border:1px solid #cfe0ff;background:#f7fbff;border-radius:8px;font-size:12.5px}
  @media (max-width:760px){.kv4{grid-template-columns:repeat(2,1fr)}}
  #toast{position:fixed;right:18px;bottom:18px;background:#1f2328;color:#fff;padding:10px 14px;
         border-radius:8px;opacity:0;transition:.2s;font-size:13px;max-width:60vw}
  #toast.on{opacity:.95}
  .foot{color:var(--muted);font-size:12px;margin-top:10px}
  /* 规则开关：全部离线规则一屏列出，勾选框左对齐，级别用现成 badge 配色 */
  .rules{display:grid;grid-template-columns:repeat(2,1fr);gap:6px 18px;
         max-height:340px;overflow:auto;padding:4px 2px}
  .rule{display:flex;gap:8px;align-items:center;font-size:12.5px;padding:3px 4px;border-radius:6px}
  .rule:hover{background:#fafbfc}
  .rule code{color:var(--muted)}
  @media (max-width:760px){
    .stats{grid-template-columns:repeat(2,1fr)}
    .rules{grid-template-columns:1fr}
  }
</style>
</head>
<body>
<header>
  <h1>EasyBOM 审计台</h1>
  <span class="meta" id="buildMeta" data-build-version="v__VERSION__">EasyBOM v__VERSION__ · <span id="connState">正在连接本地服务…</span></span>
  <details class="meta" id="buildDetails" style="margin-left:auto">
    <summary style="cursor:pointer">关于 / 技术信息</summary>
    <span id="buildTech">本地服务 127.0.0.1 · 规则集 __RULESET__ · 启动后显示构建版本</span>
    <div id="feedbackInfo" style="margin-top:4px">反馈与联系：<a href="https://github.com/MYY2798/easybom/issues/new/choose" onclick="return extOpen(this.href)">GitHub Issues</a>（推荐） · 备用邮箱：<a href="mailto:a124739760@foxmail.com?subject=%E3%80%90EasyBOM%20%E5%8F%8D%E9%A6%88%E3%80%91" onclick="return extOpen(this.href)">a124739760@foxmail.com</a></div>
  </details>
</header>
<main>
  <div class="card" id="guideBox" style="padding:10px 14px">
    <div class="row" style="gap:8px;flex-wrap:wrap">
      <b>第一次使用（5 步）</b>
      <span class="muted" id="guideSteps">① 导入 BOM → ② 同步当前工程 → ③ 上传贴片坐标（CPL）→ ④ 运行打样前检查 → ⑤ 导出交付资料</span>
    </div>
    <div class="foot">仅采购 BOM 或个人打样任务不强制上传 CPL；当前步骤状态会随操作自动更新。</div>
  </div>
  <div class="card">
    <div id="drop">
      <b>把 BOM 拖到这里</b>，或点击选择文件（CSV / XLSX，多 sheet 自动合并）
      <div class="foot">文件只发到本机服务 127.0.0.1，不上传外网</div>
    </div>
    <input id="file" type="file" accept=".csv,.xlsx,.xls" hidden>
    <div class="modes" id="modes">
      <button class="mode on" data-mode="offline"><b>① 离线规则</b><span>不联网 · 0 元 · 全部离线规则，秒出</span></button>
      <button class="mode" data-mode="paste"><b>② AI 一键分析</b><span>自动生成审计表 · 有 Key 直连，无 Key 用 DeepSeek 网页版 0 元</span></button>
      <button class="mode" data-mode="api"><b>③ 自带 Key 联网</b><span>问题多时自动分批 · 约 1 分钱/千条</span></button>
    </div>
    <div class="supplybar" id="supplybar">
      <label><input type="checkbox" id="lcscToggle"> 供应链校验：联网核对立创商城</label>
      <span class="muted">库存 / 价格 / 交期 / 生命周期 / RoHS / 替代料 · 免账号免 Key · 匿名额度有限（进度本机缓存 24h，重跑自动续查）· 默认关闭不联网</span>
    </div>
    <div class="row" style="margin-top:12px">
      <span class="muted">当前模式：<b id="modeName">离线规则</b> · 规则结论三档完全一致，只有 AI 复核的来源不同</span>
      <span class="grow"></span>
      <button id="readEda" style="display:none">从当前工程读取 BOM</button>
      <button id="togglePaste">直接粘贴 BOM 文本</button>
      <button id="openKey">设置 Key</button>
      <button id="openRules">规则开关</button>
      <label class="muted">规则包
        <select id="rulePack" style="border:1px solid var(--line);border-radius:6px;padding:4px 8px;font:inherit;background:#fff">
          <option value="">默认规则</option>
          <option value="strict">工程严格包（打样推荐）</option>
        </select>
      </label>
      <button id="importPack" title="导入本团队自定义的规则包 JSON（字段：name/label/rules）">导入规则包</button>
      <input id="packFile" type="file" accept=".json,application/json" hidden>
    </div>
    <div class="foot" id="keyState">③ 模式未配置 Key：点「设置 Key」填自己的，或改用 ① ② 两种不花钱的方式</div>
    <div id="pasteBox" style="display:none;margin-top:12px">
      <textarea id="paste" placeholder="从 EDA 导出的 BOM（Tab 或逗号分隔，含表头）粘贴到这里"></textarea>
      <div class="row" style="margin-top:8px">
        <button class="primary" id="runPaste">审计这段 BOM</button>
      </div>
    </div>
  </div>

  <div id="keyPanel" class="card" style="display:none">
    <div class="row" style="margin-bottom:10px">
      <b>③ 自带 Key 联网 · 模型设置</b>
      <span class="grow"></span>
      <span class="muted" id="keyWhere">存在本机 %APPDATA%\\easybom\\config.json，不进仓库</span>
    </div>
    <div class="row" style="margin-bottom:8px">
      <span class="muted" style="width:76px">厂商</span>
      <input type="text" id="cfgProvider" placeholder="deepseek" style="min-width:160px">
      <span class="muted" style="width:76px">模型</span>
      <input type="text" id="cfgModel" placeholder="deepseek-chat" style="min-width:200px">
    </div>
    <div class="row" style="margin-bottom:8px">
      <span class="muted" style="width:76px">接口地址</span>
      <input type="text" id="cfgBase" placeholder="https://api.deepseek.com/v1" style="min-width:420px">
    </div>
    <div class="row" style="margin-bottom:8px">
      <span class="muted" style="width:76px">API Key</span>
      <input type="text" id="cfgKey" placeholder="留空＝不修改已保存的 Key" style="min-width:420px">
      <span class="muted" id="cfgKeyHint"></span>
    </div>
    <div class="row">
      <button class="primary" id="saveKey">保存</button>
      <button id="testKey">保存并试跑当前工程</button>
      <span class="muted">只存在本机；页面不回显明文，日志也不打印</span>
    </div>
  </div>

  <div id="rulesPanel" class="card" style="display:none">
    <div class="row" style="margin-bottom:8px">
      <b>规则开关</b>
      <span class="muted">勾掉＝这条规则不参与审计（改完立即用原 BOM 重算）</span>
      <span class="grow"></span>
      <button id="saveRules" class="primary">保存并重算</button>
      <button id="closeRules">收起</button>
    </div>
    <div id="rulesList" class="rules"></div>
  </div>

  <div id="webAiCard" class="card" style="display:none">
    <div class="row" style="margin-bottom:8px">
      <b>AI 一键分析 · 直接生成 DeepSeek 审计表</b>
      <span class="grow"></span>
      <span class="pill" id="packCost">0 元</span>
    </div>
    <div class="row">
      <button class="primary" id="runWebAi">一键 AI 分析</button>
      <span class="muted" id="webAiState">点一下直接生成 AI 审计表：本机有 API Key 就直连模型；没有 Key 会自动打开 DeepSeek 网页版，首次登录一次即可（之后自动复用）。</span>
    </div>
  </div>

  <div id="result" style="display:none">
    <div class="stats">
      <div class="stat"><div class="k">物料行</div><div class="v" id="s-items">0</div></div>
      <div class="stat err"><div class="k">Error</div><div class="v" id="s-error">0</div></div>
      <div class="stat warn"><div class="k">Warning</div><div class="v" id="s-warning">0</div></div>
      <div class="stat info"><div class="k">Info</div><div class="v" id="s-info">0</div></div>
    </div>
    <div class="supplyline" id="supplyLine" style="display:none"></div>
    <div class="prebox" id="prodSummary">
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <b>当前生产交付状态</b>
        <span id="sumProdState" class="badge muted">未预检</span>
        <span class="grow"></span>
        <button id="sumPreBtn">重新预检</button>
        <button id="sumPkgProd" class="primary">导出生产交付包</button>
        <button id="sumPkgInt">导出内部审计包</button>
      </div>
      <div id="prodSummaryBody" class="muted" style="margin-top:6px">导入 BOM、同步工程快照并上传 CPL 后运行预检；生产包与内部审计包由后端统一资格规则强制区分。</div>
    </div>
    <div class="prebox" id="preBox">
      <div class="row" style="gap:8px;flex-wrap:wrap">
        <b>打样前一键检查</b>
        <span class="muted">v0.6.7 · 汇总 BOM 审计 / 参数核对 / 多源一致性 / 坐标校验 / 供应链与成本估算，输出 PASS / REVIEW / BLOCKED / INCOMPLETE；正式生产包必须满足统一生产资格</span>
        <span class="grow"></span>
        <select id="preProfile" title="交付场景模板（决定是否需要贴片坐标校验）">
          <option value="smt">SMT 贴片（BOM/CPL/坐标/DNP/封装）</option>
          <option value="personal">个人打样 / 仅采购 BOM（不要求贴片坐标）</option>
          <option value="strict">工程严格（参数/装配版本/供应链，含坐标）</option>
          <option value="batch">企业批量生产（含库存/成本估算，含坐标）</option>
          <option value="offline">仅离线检查（同个人打样，不要求坐标）</option>
        </select>
        <button class="primary" id="runPreflight">开始打样前检查</button>
      </div>
      <div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px">
        <span class="muted">企业批量/工程变更资料（JSON/CSV，可选）：</span>
        <label class="muted">批准物料 <input type="file" id="preApproved" accept=".json" style="width:auto"></label>
        <label class="muted">变更记录 <input type="file" id="preChangeRecord" accept=".json" style="width:auto"></label>
        <label class="muted">上一版 BOM <input type="file" id="prePrevBom" accept=".csv" style="width:auto"></label>
      </div>
      <div id="preOut" class="pout2 muted">点击后自动复用当前 BOM、EDA 工程快照、最近一次参数核对、供应链结果、会话豁免与修复记录；缺少的必需资料会记入 INCOMPLETE，不会当作通过。</div>
    </div>
    <div class="projectbox" id="projectBox">
      <div class="row">
        <b>工程实例与修改同步</b>
        <span class="muted">统一关联原理图 / PCB / BOM 器件实例；工程变化后标记旧结果过期，可只重核受影响位号</span>
        <span class="grow"></span>
        <button id="syncProjectBtn" style="display:none">刷新工程快照</button>
        <button id="quickRecheckBtn" class="primary" style="display:none">重新核对相关器件</button>
        <button id="fullRecheckBtn" style="display:none">全量重新审计</button>
      </div>
      <div id="projectOut" class="pout muted">审计后点击「刷新工程快照」可建立实例索引并检测工程修改；单文件/静态快照模式不会读取 EDA 工程。</div>
    </div>
    <div class="consbox" id="consBox">
      <div class="row">
        <b>多源工程一致性 · 原理图 / PCB / BOM / CPL / 采购核对</b>
        <span class="muted">v0.6.3 · 15 条跨源规则 + 一致性矩阵 + 联合核对报告；缺少数据不当作通过</span>
        <span class="grow"></span>
        <select id="consProfile" title="分级检查模板">
          <option value="strict">工程严格（BOM+原理图+PCB+CPL）</option>
          <option value="personal">个人打样（BOM 必需）</option>
          <option value="smt">SMT 批量（BOM+CPL）</option>
          <option value="production">完整生产（全部+目录）</option>
        </select>
        <button class="primary" id="runConsistency">开始多源一致性检查</button>
      </div>
      <div class="row" style="margin-top:8px;gap:8px;flex-wrap:wrap;align-items:center">
        <label class="muted">工程快照 JSON <input type="file" id="consSnapshot" accept=".json,application/json"></label>
        <label class="muted">PCB 导出清单 <input type="file" id="consPcb" accept=".csv,.xlsx,.xls"></label>
        <label class="muted">CPL 坐标（与生产文件一致性共用同一活动 CPL；CSV/XLSX/XLS/TXT/TSV） <input type="file" id="consCpl" accept=".csv,.xlsx,.xls,.txt,.tsv"></label>
        <label class="muted">参数目录（可选） <input type="file" id="consCatalog" accept=".json,.csv,.xlsx,.xls,.xlsm"></label>
        <label class="muted" style="display:inline-flex;align-items:center;gap:4px"><input type="checkbox" id="consUseVerify"> 复用最近一次参数核对</label>
      </div>
      <div id="consOut" class="cout muted">未上传工程快照时，若在嘉立创 EDA 内打开本页会自动读取当前工程；PCB/CPL/目录不提供时相关规则记入“未执行”，不会显示为通过。</div>
    </div>
    <div class="cplbox" id="cplBox">
      <div class="row" style="margin-bottom:0">
        <b>生产文件一致性 · BOM ↔ 贴片坐标（CPL）</b>
        <span class="muted">生产文件一致性 / 多源一致性 / 预检 / 交付包共用这一份活动 CPL；上传后会绑定当前 BOM 版本与 PCB 快照，换文件或换快照旧通过结果立即失效</span>
        <span class="grow"></span>
        <span id="activeCplLabel" class="muted">未选择坐标文件</span>
        <button id="pickCpl">选择坐标文件</button>
        <input id="cplFile" type="file" accept=".csv,.xlsx,.xls,.txt,.tsv" hidden>
        <button id="clearCpl">清除 CPL</button>
      </div>
      <div id="cplOut" class="cplout muted">上传贴片坐标文件（支持 CSV / XLSX / XLS / TXT / TSV，需含位号、X、Y 列）即可核对；换文件后旧结果立即失效，重新验证前不能导出正式生产包。</div>
    </div>

    <div class="verifybox" id="verifyBox">
      <div class="row">
        <b>采购料号参数交叉核对</b>
        <span class="muted">v0.6.1 · 支持 JSON/CSV/XLSX 参数目录、供应链结果复用、可信度指标与证据链</span>
      </div>
      <div class="row" style="margin-top:8px">
        <button id="pickVerifyCatalog">选择参数目录（JSON/CSV/XLSX）</button>
        <input id="verifyCatalogFile" type="file" accept=".json,.csv,.xlsx,.xlsm,application/json,text/csv" hidden>
        <span id="verifyCatalogName" class="muted">未选择参数目录</span>
        <button id="verifyTemplate">下载目录模板</button>
        <button id="pickVerifyParams">要求参数 JSON（可选）</button>
        <input id="verifyParamsFile" type="file" accept=".json,application/json" hidden>
        <span id="verifyParamsName" class="muted">未选择</span>
        <span class="grow"></span>
        <label class="muted" style="display:inline-flex;align-items:center;gap:4px"><input type="checkbox" id="verifyReuseSupply"> 复用本次供应链结果</label>
        <button class="primary" id="runVerify" disabled>开始参数核对</button>
        <button id="verifyDownload" style="display:none">下载 JSON</button>
      </div>
      <div id="verifyMapInfo" class="muted" style="margin-top:6px">目录支持 JSON / CSV / XLSX；表头自动识别中英文别名，导入异常只提示不丢行；多来源冲突报 Warning。只核对 BOM 明确写出的要求，未匹配/冲突/缺值不计入核对完成率。</div>
      <div id="verifyOut" class="vout muted">选择参数目录并完成 BOM 审计后点击「开始参数核对」；结果会带 verificationId 与证据编号可回查。</div>
    </div>

    <div class="tabs">
      <div class="tab on" data-tab="issues">问题清单</div>
      <div class="tab" data-tab="items">物料明细</div>
      <div class="tab" data-tab="ai">AI 审计表</div>
      <div class="tab" data-tab="diff">改版对比</div>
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
        <button id="expAi">导出 AI 审计表</button>
        <button id="expReport">导出 HTML 报告</button>
        <button id="expDocx">导出 Word 报告</button>
        <button id="expFeedback">导出问题反馈</button>
      </div>
      <div id="view"></div>
      <div id="locateBox" class="cplbox" style="display:none;margin-top:8px"></div>
    </div>
    <div class="assistbar" id="assistbar">
      <div class="assistcard">
        <div class="row"><span class="t">问一问</span><span class="muted">基于当前结果回答，如「R1 为什么报 Warning？」「这套要多少钱？」「怎么改？」</span></div>
        <div class="row" style="margin-top:6px">
          <input type="text" id="askInput" placeholder="输入问题后回车，例如：有哪些 Error？">
          <button class="primary" id="askBtn">提问</button>
          <label class="muted" title="勾选后若本机已配置 API Key，会请模型基于规则事实解释（不编造料号/价格）"><input type="checkbox" id="askAi"> 用 AI 深答</label>
        </div>
        <div id="askOut" class="muted" style="white-space:pre-wrap;margin-top:6px;font-size:12.5px">问一个关于位号、规则或下单的问题。</div>
      </div>
      <div class="assistcard">
        <div class="row"><span class="t">修复建议</span><span class="muted" id="fixStats" style="margin-left:6px"></span></div>
        <div id="fixList" class="fixlist"></div>
        <div class="row">
          <button id="expFixed">导出修订 BOM（应用自动修复）</button>
          <button id="expFixRecord">导出修改记录</button>
          <button id="pickUndo" title="上传修订后的 BOM CSV，按修改记录安全撤销；人工改过的项会提示冲突且不覆盖">上传修订 BOM 撤销</button>
          <input id="undoFile" type="file" accept=".csv" hidden>
          <button id="writeEda" style="display:none" title="仅在嘉立创 EDA 扩展内可用：把自动推断出的分类写回原理图器件属性">写回 EDA（分类）</button>
          <span class="muted">只修确定性字段；写回仅改 EDA 器件「分类」属性，数量请在工程内确认</span>
        </div>
      </div>
    </div>
    <div class="orderbar" id="orderbar">
      <div class="row" style="margin-bottom:6px">
        <span class="t">打样下单清单</span>
        <span class="muted">只列本工程要贴的物料 · 默认 1 套（1 块完整板）</span>
        <span class="grow"></span>
        <label class="muted">打样套数
          <select id="boardQty">
            <option value="1" selected>1 套（默认）</option>
            <option value="2">2 套</option>
            <option value="3">3 套</option>
            <option value="5">5 套</option>
            <option value="10">10 套</option>
          </select>
        </label>
      </div>
      <div class="muted" id="orderStats" style="margin-bottom:6px"></div>
      <div class="ordertable"><table id="orderTable"></table></div>
      <div class="row">
        <button class="primary" id="goOrder">去立创商城看价下单</button>
        <button id="expBom">导出 1 套下单 BOM</button>
        <span class="muted" id="orderHint">清单只含本工程要贴的料；数量按「单套用量 × 套数」算，价格与起订量以立创商城页面为准</span>
      </div>
    </div>
    <div class="foot" id="srcLine"></div>
  </div>

</main>
<div id="toast"></div>

<script>
/* P0-01：由 server.render_page() 从 easybom/eda_snapshot_basis.json 注入的唯一坐标基准定义 */
const EDA_SNAPSHOT_BASIS_CONST = __EDA_SNAPSHOT_BASIS__;
const S = { data:null, level:'ALL', q:'', tab:'issues', collapsed:new Set(),
            mode:'offline', lcsc:false, orderUrl:'', webBusy:false, boards:1, rulePack:'', cpl:null,
            feedback:{}, fixSelected:new Set(), locate:null, project:null, issueStatuses:{}, recheckBusy:false,
            verify:null, catalogText:'', catalogName:'', verifyParamsText:'', verifyParamsName:'',
            consistency:null, consBusy:false, preflight:null, preBusy:false,
            cplSeq:0, cplUploadingName:'', cplAbort:null };
const MODE_LABEL = { offline:'离线规则', paste:'AI 一键分析', api:'自带 Key 联网' };
const $ = (id) => document.getElementById(id);
/* v0.5.3：所有 /api 请求自动带上当前 auditId，服务端据此隔离多标签页的审计会话。 */
const _easybomRawFetch = window.fetch ? window.fetch.bind(window) : null;
if(_easybomRawFetch){
  window.fetch = function(url, opts){
    try{
      const u = typeof url === 'string' ? url : ((url && url.url) || '');
      if(u.indexOf('/api/') === 0 && S.data && S.data.auditId){
        opts = Object.assign({}, opts || {});
        const headers = new Headers(opts.headers || {});
        headers.set('X-EasyBOM-Audit-Id', S.data.auditId);
        opts.headers = headers;
      }
    }catch(e){ /* 非浏览器环境或 Headers 不可用时退回普通请求 */ }
    return _easybomRawFetch(url, opts);
  };
}

function toast(msg, ms){
  const t = $('toast'); t.textContent = msg; t.classList.add('on');
  clearTimeout(t._h); t._h = setTimeout(()=>t.classList.remove('on'), ms || 2600);
}
function esc(s){
  return String(s==null?'':s).replace(/[&<>"]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
}

/* ---------- 发起审计 ---------- */
async function runFile(file){
  const url = '/api/audit-file?name=' + encodeURIComponent(file.name) + '&mode=' + S.mode
            + '&lcsc=' + (S.lcsc ? '1' : '0');
  const resp = await fetch(url, {method:'POST', body: await file.arrayBuffer()});
  await handle(resp);
}
async function runText(text, name){
  const resp = await fetch('/api/audit', {
    method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({bomText:text, name:name||'粘贴的BOM', mode:S.mode, lcsc:S.lcsc})
  });
  await handle(resp);
}
async function handle(resp){
  let data;
  try { data = await resp.json(); } catch(e){ toast('服务返回异常'); return; }
  if(!resp.ok || data.error){ toast('审计失败：' + (data.error||resp.status)); return; }
  apply(data);
  // 当前选的是 ② 网页版 AI：导入 BOM / 从 EDA 读取完成后直接自动分析，不用再点第二次
  if(S.mode === 'paste' && !(data.ai && (data.ai.rows || []).length)){
    await runWebAi();
  }
}
/* P0-03：所有 CPL 入口（pickCpl / consCpl / 预检 / 打包）统一走 /api/cpl-check 登记的唯一活动 CPL */
function invalidateCplResults(){
  // 换文件/清除/失败时统一失效：旧 S.cpl、旧预检、旧一致性结果一个都不能残留
  S.cpl = null; S.preflight = null; S.consistency = null;
  renderPreflight(); renderConsistency(); renderProdSummary();
}
async function runCplFile(file){
  const out = $('cplOut');
  if(!out) return;
  const seq = (S.cplSeq = (S.cplSeq || 0) + 1);
  if(S.cplAbort){ try{ S.cplAbort.abort(); }catch(e){} }
  const abort = new AbortController();
  S.cplAbort = abort;
  S.cplUploadingName = file.name || 'cpl';
  // v0.6.7 第六轮：开始更换文件就立即使旧 PASS/预检/导出资格失效，不等上传结果
  invalidateCplResults();
  if($('activeCplLabel')) $('activeCplLabel').textContent = '正在验证新文件：' + S.cplUploadingName + '（旧结果已失效）';
  out.className = 'cplout muted';
  out.textContent = '正在核对 ' + S.cplUploadingName + ' … 验证完成前旧结果已失效，不能导出正式生产包。';
  let resp, data;
  try{
    resp = await fetch('/api/cpl-check?name=' + encodeURIComponent(file.name), {
      method:'POST', body: await file.arrayBuffer(), signal: abort.signal
    });
    data = await resp.json().catch(() => ({}));
  }catch(e){
    if(seq !== S.cplSeq) return 0;  // 已被更新的上传/清除操作取代
    S.cplUploadingName = '';
    if($('activeCplLabel')) $('activeCplLabel').textContent = '未选择有效坐标文件';
    out.className = 'cplout muted';
    out.textContent = '坐标文件核对失败：' + ((e && e.name === 'AbortError') ? '已被新的上传操作取代' : '服务未响应或读取失败')
      + '；旧验证结果已失效，当前无有效 CPL，不能导出正式生产包。';
    renderProdSummary();
    return 0;
  }
  if(seq !== S.cplSeq) return 0;
  S.cplUploadingName = '';
  if(!resp.ok || data.error){
    // 服务端已清除旧活动 CPL；前端也保持空状态并明确当前有效文件为“无”
    S.cpl = null;
    if($('activeCplLabel')) $('activeCplLabel').textContent = '未选择有效坐标文件（新文件验证失败）';
    out.className = 'cplout muted';
    out.textContent = '坐标文件核对失败（' + (file.name || '新文件') + '）：' + (data.error || ('HTTP ' + resp.status))
      + '。旧验证结果已失效，当前无有效 CPL；重新上传正确文件并再次预检前不能导出正式生产包。';
    renderPreflight(); renderConsistency(); renderProdSummary();
    return 0;
  }
  S.cpl = data;
  // 新 CPL 已验证成功：保留新的 S.cpl，但旧预检/一致性/生产资格必须失效，等待重新预检
  S.preflight = null; S.consistency = null;
  renderPreflight(); renderConsistency(); renderCpl(); renderProdSummary();
  return 1;
}
const SNAP_STATE_LABEL = {PASSED:'PCB 与贴片坐标一致', FAILED:'发现 PCB 与贴片坐标不一致', UNVERIFIED:'坐标尚未完成验证', NOT_APPLICABLE:'无需坐标验证 / 缺少必需数据', STALE:'文件或工程已变化，等待重新验证'};
const SNAP_STATE_CLASS = {PASSED:'Info', FAILED:'Error', UNVERIFIED:'Warning', NOT_APPLICABLE:'muted', STALE:'Warning'};
function snapshotStateHtml(sv, prefix){
  if(!sv || !sv.status){
    return '<span class="badge muted">坐标尚未完成验证</span><span class="muted">尚未取得坐标校验结果（不是“错误 0 个”）</span>';
  }
  const st = String(sv.status || '').toUpperCase();
  const label = SNAP_STATE_LABEL[st] || st;
  const cls = SNAP_STATE_CLASS[st] || 'muted';
  const compared = Number(sv.compared || 0), matched = Number(sv.matched || 0), mismatched = Number(sv.mismatched || 0);
  let s = '<span class="badge ' + cls + '" data-snap-state="' + esc(st) + '">' + esc(label) + '</span>';
  if(st === 'PASSED' || st === 'FAILED'){
    s += '<span class="muted">PCB↔CPL 坐标比较：已比对 ' + compared + ' 个位号 · 匹配 ' + matched + ' · 不一致 ' + mismatched +
         ' · 容差 ' + esc(String((sv.tolerance||{}).positionMm ?? '0.05')) + ' mm</span>';
    if(!compared) s += '<span class="muted">（未实际比较任何位号，不得显示为坐标无误）</span>';
  }else if(st === 'UNVERIFIED'){
    s += '<span class="muted">已执行比较：否（compared=' + compared + '，matched=' + matched + '）' + (sv.reason ? ' · ' + esc(sv.reason) : '') + '</span>';
  }else{
    s += (sv.reason ? '<span class="muted">' + esc(sv.reason) + '</span>' : '');
  }
  if(prefix) s = prefix + s;
  return s;
}
function renderCpl(){
  const out = $('cplOut');
  const d = S.cpl;
  if($('activeCplLabel')) $('activeCplLabel').textContent = d && (d.cpl || d.cplFileName) ? ('当前活动 CPL：' + (d.cplFileName || d.cpl) + (d.activeCpl && d.activeCpl.sourceHash ? ' · ' + d.activeCpl.sourceHash : '')) : '未选择坐标文件';
  if(!out || !d) return;
  const c = d.counts || {};
  const sk = d.skippedReasons || {};
  const bomOk = d.bomCplValidation ? !!d.bomCplValidation.ok : !!d.ok;
  const badge = bomOk ? 'Info' : 'Error';
  let html = '<div class="row" style="gap:8px;flex-wrap:wrap">' +
    '<span class="badge ' + badge + '">' + (bomOk ? 'BOM↔CPL 位号/字段一致' : 'BOM↔CPL 位号/字段不一致') + '</span>' +
    '<span>应贴位号 ' + d.smtExpected + ' · CPL 唯一位号 ' + d.cplUnique + ' · BOM↔CPL 匹配 ' + d.matched + '</span>' +
    '<span class="muted">Error ' + (c.Error||0) + ' · Warning ' + (c.Warning||0) + ' · Info ' + (c.Info||0) + '</span>' +
    '<span class="muted">已跳过：DNP ' + (sk.dnp||0) + ' · 手焊/直插 ' + (sk.throughHole||0) +
    ' · 测试点/结构件 ' + (sk.testOrMechanical||0) + ' · 选装 ' + (sk.optional||0) +
    ' · 待人工确认 ' + (sk.needsReview||0) + '</span>' +
    '</div>';
  // P1-02：BOM↔CPL 位号匹配与 PCB↔CPL 坐标比较分开显示，四态用面向用户的文案
  const sv = d.cplSnapshotValidation || {};
  html += '<div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px" id="cplSnapshotRow">'
    + '<b style="font-weight:600">PCB↔CPL 坐标：</b>' + snapshotStateHtml(sv) + '</div>';
  const reasons = (d.productionEligibility && d.productionEligibility.blockingReasons) || d.blockingReasons || [];
  if(reasons.length){
    html += '<div class="muted" style="margin-top:4px">暂不能作为正式生产资料：' + esc(reasons.slice(0, 3).join('；')) + '</div>';
  }
  const issues = d.issues || [];
  if(issues.length){
    html += '<div style="max-height:210px;overflow:auto;margin-top:6px"><table><thead><tr>' +
      '<th style="width:70px">级别</th><th style="width:80px">位号</th><th>问题</th><th style="width:240px">建议</th>' +
      '</tr></thead><tbody>';
    for(const it of issues){
      html += '<tr><td><span class="badge ' + esc(it.level) + '">' + esc(it.level) + '</span></td>' +
        '<td class="mono">' + esc((it.designators||[]).join(', ') || '—') + '</td>' +
        '<td>' + esc(it.message||'') + '</td><td class="muted">' + esc(it.suggestion||'') + '</td></tr>';
    }
    html += '</tbody></table></div>';
  }else if(d.fileValidation && d.fileValidation.ok === false){
    html += '<div style="margin-top:6px">坐标文件本身校验未通过：' + esc((d.fileValidation.errors || []).slice(0,3).join('；')) + '</div>';
  }else{
    html += '<div style="margin-top:6px" class="muted">BOM↔CPL 位号/字段未发现异常（' + esc(d.cpl || 'CPL') + '）。PCB↔CPL 坐标是否一致以上方四态结果为准。</div>';
  }
  if(d.skippedRows) html += '<div class="muted" style="margin-top:4px">坐标文件有空位号行已跳过：' + d.skippedRows + ' 行</div>';
  out.className = 'cplout';
  out.innerHTML = html;
  // 技术细节折叠，不干扰主状态
  if(sv && (sv.issues || []).length){
    const det = document.createElement('details');
    det.className = 'muted'; det.style.marginTop = '4px';
    det.innerHTML = '<summary>技术详情（坐标校验 issues / 单位 / 基准）</summary><pre style="white-space:pre-wrap;font-size:11.5px">'
      + esc(JSON.stringify({unit:sv.unit, tolerance:sv.tolerance, issues:sv.issues}, null, 2)) + '</pre>';
    out.appendChild(det);
  }
}
async function clearActiveCpl(){
  const seq = (S.cplSeq = (S.cplSeq || 0) + 1);
  if(S.cplAbort){ try{ S.cplAbort.abort(); }catch(e){} }
  S.cplUploadingName = '';
  // 先清理页面旧状态，避免请求期间仍显示旧 PASS/可导出
  invalidateCplResults();
  if($('cplOut')){ $('cplOut').className = 'cplout muted'; $('cplOut').textContent = '正在清除活动 CPL，旧验证结果已失效…'; }
  if($('activeCplLabel')) $('activeCplLabel').textContent = '正在清除坐标文件…';
  try{
    const r = await fetch('/api/cpl-clear', {method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'});
    const d = await r.json().catch(() => ({}));
    if(seq !== S.cplSeq) return;
    if(!r.ok || d.error){ toast('清除 CPL 失败：' + (d.error || r.status)); }
  }catch(e){
    if(seq === S.cplSeq) toast('清除 CPL 失败：' + (e && e.message ? e.message : e));
  }
  if(seq !== S.cplSeq) return;
  S.cpl = null; S.preflight = null; S.consistency = null;
  if($('cplOut')){ $('cplOut').className = 'cplout muted'; $('cplOut').textContent = '已清除活动 CPL；当前无有效坐标文件。SMT 贴片任务重新预检会因缺少 CPL 被阻断。'; }
  if($('activeCplLabel')) $('activeCplLabel').textContent = '未选择坐标文件';
  renderPreflight(); renderConsistency(); renderProdSummary();
}
/* v0.6 采购料号参数交叉核对：读取本地目录/要求 JSON，调用 /api/verify 并渲染摘要、问题表、覆盖率与证据链 */
function readJsonFile(file, cb){
  const reader = new FileReader();
  reader.onload = () => {
    try { JSON.parse(String(reader.result || '')); cb(null, String(reader.result || '')); }
    catch(e){ cb('JSON 解析失败：' + e.message); }
  };
  reader.onerror = () => cb('读取文件失败');
  reader.readAsText(file);
}
async function setVerifyCatalog(file){
  $('verifyCatalogName').textContent = '正在导入 ' + file.name + ' …';
  try{
    const resp = await fetch('/api/catalog/import?name=' + encodeURIComponent(file.name), {
      method:'POST', body: await file.arrayBuffer()
    });
    const data = await resp.json();
    if(!resp.ok || data.error){ toast('目录导入失败：' + (data.error || resp.status)); $('verifyCatalogName').textContent = '目录导入失败'; return; }
    S.catalogPayload = data;
    S.catalogText = JSON.stringify(data);
    S.catalogName = file.name;
    S.verify = null;
    $('verifyCatalogName').textContent = file.name + '（' + ((data.entries || []).length) + ' 条）';
    const rep = data.importReport || {};
    const sheets = (rep.sheets || []).map(x => x.name).filter(Boolean).join('、');
    $('verifyMapInfo').textContent = '已导入 ' + ((data.entries || []).length) + ' 条；工作表：' + (sheets || '—') +
      '；识别列 ' + Object.keys(rep.mappedFields || {}).length + ' 个；未识别列 ' + ((rep.unknownHeaders || []).length) +
      ' 个；警告 ' + ((rep.warnings || []).length) + ' 条；问题 ' + ((rep.issues || []).length) + ' 条' +
      (((rep.unknownHeaders || []).length) ? ('（未识别：' + (rep.unknownHeaders || []).join('、') + '）') : '');
    $('runVerify').disabled = false;
    $('verifyDownload').style.display = 'none';
    $('verifyOut').className = 'vout muted';
    $('verifyOut').textContent = '已加载目录 ' + file.name + '，点击「开始参数核对」；若 BOM 有变化请重新审计后再点一次。';
  }catch(e){
    toast('目录导入失败：服务未响应');
    $('verifyCatalogName').textContent = '目录导入失败';
  }
}
function setVerifyParams(file){
  readJsonFile(file, (err, text) => {
    if(err){ toast(err); $('verifyParamsName').textContent = '要求文件读取失败'; return; }
    S.verifyParamsText = text; S.verifyParamsName = file.name;
    $('verifyParamsName').textContent = file.name;
  });
}
async function runParameterVerify(){
  if(!S.catalogText && !S.catalogPayload){ toast('请先选择参数目录（JSON/CSV/XLSX）'); return; }
  if(!S.data){ toast('请先导入并审计 BOM，再做参数核对'); return; }
  const out = $('verifyOut');
  out.className = 'vout muted';
  out.textContent = '正在核对当前 BOM 与采购参数目录…';
  let params = null;
  if(S.verifyParamsText){
    try { params = JSON.parse(S.verifyParamsText); }
    catch(e){ out.textContent = '要求参数 JSON 解析失败：' + e.message; return; }
  }
  let resp, data;
  try{
    resp = await fetch('/api/verify', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({
        catalog: S.catalogPayload || S.catalogText,
        catalogName: S.catalogName || '页面上传参数目录',
        params: params,
        reuseSupply: !!($('verifyReuseSupply') && $('verifyReuseSupply').checked)
      })
    });
    data = await resp.json();
  }catch(e){
    out.textContent = '参数核对失败：服务未响应'; return;
  }
  if(!resp.ok || data.error){
    out.textContent = '参数核对失败：' + (data.error || resp.status); return;
  }
  S.verify = data;
  $('verifyDownload').style.display = '';
  renderVerify();
  toast('参数核对完成：Error ' + ((data.summary||{}).errorCount||0));
}
function normValueText(ev, key){
  const v = ev ? ev[key] : null;
  if(v == null || v === '') return '—';
  if(typeof v === 'number' && ev.parameter === 'tolerance') return (v * 100) + '%';
  const unit = ev.unit && ev.unit !== '比例' ? (' ' + ev.unit) : '';
  return String(v) + unit;
}
function renderEvidenceDetail(ev){
  const box = $('verifyEvidenceDetail');
  if(!box || !ev) return;
  const src = ev.sourceUrl ? (' <a href="' + esc(ev.sourceUrl) + '" target="_blank" rel="noopener">来源链接</a>') : '';
  box.innerHTML = '<b>证据 ' + esc(ev.evidenceId || '') + ' · ' + esc(ev.label || ev.parameter || '') + '</b>' +
    '<div>位号：<span class="mono">' + esc((ev.designators||[]).join(', ') || '—') + '</span>' +
    ' · 采购料号：<span class="mono">' + esc(ev.supplierPn || '—') + '</span>' +
    ' · 状态：' + esc(ev.status || '') + '</div>' +
    '<div>BOM 原值：' + esc(ev.bomRaw == null ? '—' : ev.bomRaw) +
    ' · BOM 归一值：' + esc(normValueText(ev, 'bomNormalized')) + '</div>' +
    '<div>目录原值：' + esc(ev.catalogRaw == null ? '—' : ev.catalogRaw) +
    ' · 目录归一值：' + esc(normValueText(ev, 'catalogNormalized')) +
    ' · 单位：' + esc(ev.unit || '—') + '</div>' +
    '<div>目录来源：' + esc(ev.catalogSource || '—') + src + ' · 数据时间：' + esc(ev.retrievedAt || '—') + '</div>' +
    ((ev.conflictValues && ev.conflictValues.length) ? '<div>多来源冲突值：' + esc(ev.conflictValues.join(' / ')) + '</div>' : '');
  box.style.display = '';
}
async function showEvidence(eid){
  let ev = (S.verify && S.verify.evidence || []).find(x => x.evidenceId === eid);
  if(!ev){
    try{
      const vid = S.verify && S.verify.verificationId;
      const url = vid ? ('/api/verifications/' + encodeURIComponent(vid) + '/evidence/' + encodeURIComponent(eid))
                      : ('/api/evidence/' + encodeURIComponent(eid));
      const r = await fetch(url);
      if(r.ok) ev = await r.json();
    }catch(e){}
  }
  if(ev) renderEvidenceDetail(ev); else toast('未找到证据 ' + eid + '（可能结果已过期）');
}
const CHECK_STATUS_LABELS = {match:'一致',meets_requirement:'满足要求',mismatch:'不符',
  missing_actual:'缺目录值',missing_requirement:'要求无法解析',source_conflict:'来源冲突',
  identity_unresolved:'身份未确认',ambiguous:'身份歧义',not_applicable:'不适用'};
function verifyStatusLabel(st){ return CHECK_STATUS_LABELS[st] || st || ''; }
function exportVerifyCsv(){
  if(!S.verify){ toast('先完成一次参数核对'); return; }
  const rows = [['checkId','位号','参数','检查状态','要求值','目录值','证据编号']];
  for(const c of (S.verify.parameterChecks || [])){
    if(['match','meets_requirement'].includes(c.status)) continue;
    rows.push([c.checkId, (c.designators||[]).join(' '), c.parameter, verifyStatusLabel(c.status),
               c.expected == null ? '' : c.expected, c.actual == null ? '' : c.actual, (c.evidenceIds||[]).join(' ')]);
  }
  const csv = '\\ufeff' + rows.map(r => r.map(v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"').join(',')).join('\\r\\n');
  download('easybom-verify-unfinished.csv', csv);
}
function renderVerify(){
  const out = $('verifyOut');
  const d = S.verify;
  if(!out || !d) return;
  const s = d.summary || {};
  const cov = s.coverage || {};
  const metrics = s.metrics || {};
  let html = '<div class="vsum">' +
    '<span class="badge ' + ((s.errorCount||0) ? 'Error' : 'Info') + '">' + ((s.errorCount||0) ? '发现不符' : '未发现不符') + '</span> ' +
    '<span>BOM ' + (s.bomItems||0) + ' 行 · 被动器件 ' + (s.passiveItems||0) + ' · 已核对 ' + (s.checked||0) + '</span> · ' +
    '<span>一致 ' + (s.matched||0) + ' · 不符 ' + (s.mismatch||0) + ' · 仅警告 ' + (s.warning||0) + '</span> · ' +
    '<span>信息不足 ' + (s.incomplete||0) + ' · 目录未收录 ' + (s.notInCatalog||0) + ' · 跳过 DNP ' + (s.skippedDnp||0) + '</span><br>' +
    '<span class="muted">Error ' + (s.errorCount||0) + ' · Warning ' + (s.warningCount||0) + ' · Info ' + (s.infoCount||0) + '</span> · ' +
    '<span class="muted">参数覆盖率（旧口径，仅目录命中）' + (cov.percent == null ? 'N/A' : cov.percent + '%') + '（' + (cov.compared||0) + ' / ' + (cov.required||0) + '）</span> · ' +
    '<span class="muted">目录：' + esc((d.catalog||{}).name || '') + '（' + ((d.catalog||{}).entries||0) + ' 条）· 结果编号 ' + esc(d.verificationId || '') + '</span>' +
    '</div>';
  const mlist = Object.values(metrics);
  if(mlist.length){
    html += '<div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px">';
    for(const m of mlist){
      const pct = m.percentage == null ? 'N/A' : m.percentage + '%';
      html += '<span class="badge Info" title="' + esc(m.scope || '') + '">' + esc(m.label || m.key) + ' ' + pct +
        '（' + (m.numerator||0) + '/' + (m.denominator||0) + '）</span>';
    }
    html += '<button id="verifyExportCsv">导出未完成清单 CSV</button></div>';
  }
  const findings = d.findings || [];
  if(findings.length){
    html += '<div style="max-height:300px;overflow:auto"><table><thead><tr>' +
      '<th style="width:66px">级别</th><th style="width:64px">位号</th><th style="width:140px">规则</th>' +
      '<th>说明</th><th style="width:110px">要求</th><th style="width:110px">目录值</th><th style="width:92px">证据</th><th style="width:220px">建议</th>' +
      '</tr></thead><tbody>';
    for(const f of findings){
      const ev = f.evidenceId ? '<button class="evlink" data-ev="' + esc(f.evidenceId) + '">' + esc(f.evidenceId) + '</button>' : '—';
      html += '<tr><td><span class="badge ' + esc(f.level) + '">' + esc(f.level) + '</span></td>' +
        '<td class="mono">' + esc((f.designators||[]).join(', ') || '—') + '</td>' +
        '<td>' + esc(f.ruleTitle || f.rule || '') + '</td>' +
        '<td>' + esc(f.message || '') + '</td>' +
        '<td>' + esc(f.required == null ? '—' : f.required) + '</td>' +
        '<td>' + esc(f.actual == null ? '—' : f.actual) + '</td>' +
        '<td>' + ev + '</td>' +
        '<td class="muted">' + esc(f.suggestion || '') + '</td></tr>';
    }
    html += '</tbody></table></div>';
  }else{
    html += '<div style="margin-top:6px">未发现采购参数不符或信息不足项。</div>';
  }
  html += '<div id="verifyEvidenceDetail" class="evdetail" style="display:none"></div>';
  const covRows = d.coverage || [];
  if(covRows.length){
    html += '<details style="margin-top:8px"><summary>参数覆盖率明细（' + covRows.length + ' 类）</summary>' +
      '<div style="max-height:240px;overflow:auto;margin-top:6px"><table><thead><tr>' +
      '<th>参数</th><th>要求数</th><th>已比对</th><th>一致</th><th>不符</th><th>缺目录值</th><th>未判定</th><th>冲突</th><th>覆盖率</th>' +
      '</tr></thead><tbody>';
    for(const r of covRows){
      html += '<tr><td>' + esc(r.label || r.parameter) + '</td><td>' + (r.required||0) + '</td><td>' + (r.compared||0) +
        '</td><td>' + (r.matched||0) + '</td><td>' + (r.mismatch||0) + '</td><td>' + (r.missingActual||0) +
        '</td><td>' + (r.missingRequirement||0) + '</td><td>' + (r.conflict||0) + '</td><td>' +
        (r.coveragePercent == null ? 'N/A' : r.coveragePercent + '%') + '</td></tr>';
    }
    html += '</tbody></table></div></details>';
  }
  const checks = d.parameterChecks || [];
  if(checks.length){
    const filter = S.verifyFilter || 'all';
    const options = [['all','全部检查项'],['unfinished','未完成（非一致/满足）'],['mismatch','明确不符'],['source_conflict','来源冲突'],['missing_actual','缺目录值'],['identity_unresolved','身份未确认/歧义']];
    html += '<div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">' +
      '<b>检查项明细（' + checks.length + ' 项）</b><select id="verifyCheckFilter">' +
      options.map(([v,t]) => '<option value="' + v + '"' + (v===filter ? ' selected' : '') + '>' + t + '</option>').join('') +
      '</select><span class="muted">状态计数：' + esc(Object.entries(s.checkStatusCounts || {}).map(([k,v]) => verifyStatusLabel(k) + ' ' + v).join(' · ')) + '</span></div>';
    const filtered = checks.filter(c => {
      if(filter === 'all') return true;
      if(filter === 'unfinished') return !['match','meets_requirement'].includes(c.status);
      if(filter === 'identity_unresolved') return ['identity_unresolved','ambiguous'].includes(c.status);
      return c.status === filter;
    });
    html += '<div style="max-height:260px;overflow:auto;margin-top:6px"><table><thead><tr>' +
      '<th>检查编号</th><th>位号</th><th>字段</th><th>要求值</th><th>目录值</th><th>状态</th><th>证据</th>' +
      '</tr></thead><tbody>';
    for(const c of filtered){
      const evs = (c.evidenceIds || []).map(id => '<button class="evlink" data-ev="' + esc(id) + '">' + esc(id) + '</button>').join(' ');
      html += '<tr><td class="mono">' + esc(c.checkId || '') + '</td>' +
        '<td class="mono">' + esc((c.designators||[]).join(', ') || c.componentId || '—') + '</td>' +
        '<td>' + esc(c.label || c.parameter || '') + '</td>' +
        '<td>' + esc(c.expected == null ? '—' : c.expected) + '</td>' +
        '<td>' + esc(c.actual == null ? '—' : c.actual) + '</td>' +
        '<td>' + esc(verifyStatusLabel(c.status)) + '</td><td>' + (evs || '—') + '</td></tr>';
    }
    html += '</tbody></table></div>';
  }
  const evidence = d.evidence || [];
  if(evidence.length){
    html += '<details style="margin-top:8px"><summary>证据链（' + evidence.length + ' 条，点击证据编号可在上方回查）</summary>' +
      '<div style="max-height:220px;overflow:auto;margin-top:6px"><table><thead><tr>' +
      '<th>证据编号</th><th>位号</th><th>参数</th><th>BOM 原值</th><th>BOM 归一值</th><th>目录原值</th><th>目录归一值</th><th>状态</th><th>来源</th><th>数据时间</th>' +
      '</tr></thead><tbody>';
    for(const ev of evidence){
      html += '<tr><td><button class="evlink" data-ev="' + esc(ev.evidenceId) + '">' + esc(ev.evidenceId) + '</button></td>' +
        '<td class="mono">' + esc((ev.designators||[]).join(', ') || '—') + '</td><td>' + esc(ev.label || ev.parameter) + '</td>' +
        '<td>' + esc(ev.bomRaw == null ? '—' : ev.bomRaw) + '</td><td>' + esc(normValueText(ev, 'bomNormalized')) + '</td>' +
        '<td>' + esc(ev.catalogRaw == null ? '—' : ev.catalogRaw) + '</td><td>' + esc(normValueText(ev, 'catalogNormalized')) + '</td>' +
        '<td>' + esc(ev.status || '') + '</td><td>' + esc(ev.catalogSource || '') + '</td>' +
        '<td>' + esc(ev.retrievedAt || '—') + '</td></tr>';
    }
    html += '</tbody></table></div></details>';
  }
  out.className = 'vout';
  out.innerHTML = html;
  out.querySelectorAll('.evlink').forEach(btn => btn.onclick = () => showEvidence(btn.dataset.ev));
  const sel = out.querySelector('#verifyCheckFilter');
  if(sel) sel.onchange = () => { S.verifyFilter = sel.value; renderVerify(); };
  const ex = out.querySelector('#verifyExportCsv');
  if(ex) ex.onclick = exportVerifyCsv;
}
/* 把一份审计结果铺到界面上：在线调用与静态快照共用这一段 */
function apply(data){
  S.data = data; S.collapsed.clear(); S.feedback = {};
  S.project = data.project || null;
  S.issueStatuses = (data.issueStatuses && data.issueStatuses.statuses) || (data.project && data.project.issueStatuses) || {};
  S.fixSelected = new Set(((data.fix && data.fix.actions) || [])
      .filter(a => a.kind === 'auto' && a.changeId).map(a => a.changeId));
  const ai = data.ai || {};
  // 结果里带了模式就以结果为准（切换模式后刷新、或从扩展进来时都是这种情况）
  if(ai.mode) setModeVisual(ai.mode);
  // 供应链校验（立创商城实时查询）开关与状态行：状态文字由服务端如实给出已核对/未核对
  const sp = data.supply || {};
  S.lcsc = !!sp.enabled;
  $('lcscToggle').checked = !!sp.enabled;
  $('supplybar').classList.toggle('on', !!sp.enabled);
  // 每次重新审计 BOM 后，旧的坐标核对结果作废，等待用户重新上传 CPL
  S.cplSeq = (S.cplSeq || 0) + 1;
  if(S.cplAbort){ try{ S.cplAbort.abort(); }catch(e){} }
  S.cpl = null; S.cplUploadingName = '';
  if($('activeCplLabel')) $('activeCplLabel').textContent = '未选择坐标文件';
  // v0.6：重新审计后旧的参数核对结果也作废，但保留已选目录，方便一键重新核对
  S.verify = null;
  if($('verifyBox')){
    $('verifyBox').style.display = window.__EASY_DATA__ ? 'none' : 'block';
    $('verifyDownload').style.display = 'none';
    $('verifyOut').className = 'vout muted';
    $('verifyOut').textContent = (S.catalogText || S.catalogPayload)
      ? ('BOM 已更新，是否使用已加载目录 ' + S.catalogName + ' 重新核对？点「开始参数核对」。')
      : '选择参数目录（JSON/CSV/XLSX）并审计 BOM 后点击「开始参数核对」。';
  }
  if($('preBox')){
    $('preBox').style.display = window.__EASY_DATA__ ? 'none' : 'block';
  }
  if($('consBox')){
    $('consBox').style.display = window.__EASY_DATA__ ? 'none' : 'block';
  }
  if($('cplBox')){
    $('cplBox').style.display = window.__EASY_DATA__ ? 'none' : 'block';
    $('cplOut').className = 'cplout muted';
    $('cplOut').textContent = '上传贴片坐标文件（支持 CSV / XLSX / XLS / TXT / TSV，需含位号、X、Y 列）即可核对；换文件后旧结果失效，不需要重新审计 BOM。';
  }
  if(sp.enabled && sp.status){
    $('supplyLine').textContent = sp.status;
    $('supplyLine').style.display = 'block';
  }else{
    $('supplyLine').style.display = 'none';
  }
  $('s-items').textContent = data.counts.items;
  $('s-error').textContent = data.counts.Error;
  $('s-warning').textContent = data.counts.Warning;
  $('s-info').textContent = data.counts.Info;

  let engine = '引擎：离线规则（未联网）';
  if(ai.available && ai.provider) engine = '引擎：' + ai.provider;
  else if(ai.mode === 'api') engine = '引擎：联网复核未成功，已回退规则摘要';
  else if(ai.mode === 'paste') engine = '引擎：规则已出表，点「一键 AI 分析」自动生成审计表';

  const cost = ai.cost && ai.cost.yuan != null
      ? ' · ' + (ai.cost.yuan > 0 ? '估算 ¥' + ai.cost.yuan : 'API 费用 ¥0')
      : '';
  const spent = ai.elapsed ? ' · 用时 ' + ai.elapsed + 's' : '';
  const ctx = data.context || {};
  const ctxLabel = ctx.projectName ? ' · 工程：' + ctx.projectName
    : (ctx.source === 'eda' && ctx.boardCount ? ' · 工程板数：' + ctx.boardCount : '');
  $('srcLine').textContent = '来源：' + data.source + ctxLabel + ' · 规则集 ' + data.ruleset
      + ' · ' + data.generatedAt + ' · ' + engine + cost + spent;

  // 网页版模式：显示一键分析卡片；不再展示需要用户手动复制的提示词和回填框
  updateWebAiCard(ai);
  S.rulePack = (data.rulePack && data.rulePack.name) || '';
  const rpSel = $('rulePack');
  if(rpSel){
    if(S.rulePack && !Array.from(rpSel.options).some(o => o.value === S.rulePack)){
      const opt = document.createElement('option'); opt.value = S.rulePack; opt.textContent = (data.rulePack && data.rulePack.label) || S.rulePack; rpSel.appendChild(opt);
    }
    rpSel.value = S.rulePack;
  }
  renderFix();
  renderOrder();
  renderProject();
  // v0.6.3：重新审计后清空旧的多源一致性结果，等待用户重新检查
  S.consistency = null;
  renderConsistency();
  // v0.6.4：重新审计后清空旧的打样前检查结果
  S.preflight = null;
  renderPreflight();
  renderProdSummary();

  $('result').style.display = 'block';
  render();
  loadFeedback();
}
/* 问题清单人工反馈：确认问题 / 误报 / 设计允许 / 稍后处理（本地记录，可导出沉淀 Benchmark） */
async function loadFeedback(){
  if(window.__EASY_DATA__) return;
  try{
    const resp = await fetch('/api/feedback');
    if(!resp.ok) return;
    const d = await resp.json();
    const map = {};
    for(const it of (d.items || [])){ if(it.finding_id) map[it.finding_id] = it.decision; }
    S.feedback = map;
    if(S.tab === 'issues' && S.data) renderIssues();
  }catch(e){ /* 静态快照或服务暂不可用时不阻塞页面 */ }
}
const FEEDBACK_LABEL = { confirmed_defect:'确认问题', false_positive:'误报', accepted_exception:'设计允许', later:'稍后处理' };
async function sendFeedback(fid, decision){
  try{
    const resp = await fetch('/api/feedback', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({findingId:fid, decision:decision})});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('反馈保存失败：' + (d.error || resp.status)); return; }
    S.feedback[fid] = decision;
    renderIssues();
    toast('已记录：' + (FEEDBACK_LABEL[decision] || decision));
  }catch(e){ toast('反馈保存失败：' + e); }
}
function updateWebAiCard(ai){
  const box = $('webAiCard');
  if(!box) return;
  const live = !window.__EASY_DATA__;
  const show = live && S.mode === 'paste' && !!S.data;
  box.style.display = show ? 'block' : 'none';
  if(!show) return;
  ai = ai || {};
  const rows = ai.rows || [];
  const btn = $('runWebAi');
  if(btn && !S.webBusy) btn.textContent = rows.length ? '重新 AI 分析' : '一键 AI 分析';
  const cost = ai.cost || {};
  const engine = ai.autoEngine || 'web';
  const yuan = cost.yuan || 0;
  const costText = yuan > 0 ? ('估算 ¥' + yuan) : '0 元';
  if(rows.length){
    $('packCost').textContent = '已出表 ' + rows.length + ' 行 · ' + costText;
  }else if(engine === 'api'){
    $('packCost').textContent = '本机 Key 直连 · 约 ¥' + (yuan || '0.001');
  }else{
    $('packCost').textContent = '0 元' + (cost.tokensIn ? ' · 约 ' + cost.tokensIn + ' tokens（网页版承担）' : '');
  }
  if(!S.webBusy){
    if(rows.length){
      const from = (ai.provider || '').indexOf('网页版') >= 0 ? 'DeepSeek 网页版' : '大模型 API';
      $('webAiState').textContent = '已由 ' + from + ' 自动生成并解析成审计表（' + costText + '）；换 BOM 或想重新核对时再点一次。';
    }else if(engine === 'api'){
      $('webAiState').textContent = '本机已配置 API Key：点一下直接调用模型生成 AI 审计表（按用量计费，约几分钱）；不需要复制粘贴任何内容。';
    }else{
      $('webAiState').textContent = '点一下会自动打开 DeepSeek 网页版、发送本工程的审计提示词，并把回复直接解析成 AI 审计表。首次使用只需在弹出的窗口登录一次，之后自动复用登录状态。';
    }
  }
}
function setModeVisual(mode){
  S.mode = mode;
  $('modeName').textContent = MODE_LABEL[mode] || mode;
  document.querySelectorAll('.mode').forEach(b => b.classList.toggle('on', b.dataset.mode === mode));
  if(typeof updateWebAiCard === 'function') updateWebAiCard(S.data && S.data.ai);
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
  // 改版对比不依赖当前结果，靠服务端的两次历史；没审过也要能点开看提示
  $('filters').style.display = S.tab === 'diff' ? 'none' : 'flex';
  if(S.tab === 'diff'){ renderDiff(); return; }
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
      const fid = r.findingId || '';
      const cur = fid ? (S.feedback[fid] || '') : '';
      const st = fid ? (S.issueStatuses[fid] || null) : null;
      const stLabel = st ? (ISSUE_STATUS_LABEL[st.status] || st.status) : '';
      const stColor = st && st.status === 'Waived' ? '#6b7280' : (st && st.status === 'Resolved' ? '#166534' : (st && st.status === 'Changed' ? '#b45309' : '#3730a3'));
      const stBg = st && st.status === 'Waived' ? '#f3f4f6' : (st && st.status === 'Resolved' ? '#f0fdf4' : (st && st.status === 'Changed' ? '#fffbeb' : '#eef2ff'));
      const stBadge = st ? '<span title="' + esc(st.note || '') + '" style="margin-left:6px;padding:1px 6px;border-radius:999px;font-size:11px;background:' + stBg + ';color:' + stColor + '">' + esc(stLabel) + '</span>' : '';
      let fbHtml = '';
      if(fid){
        fbHtml = '<div class="fbrow" style="margin-top:5px;display:flex;gap:4px;flex-wrap:wrap">';
        for(const [dec, label] of Object.entries(FEEDBACK_LABEL)){
          const on = cur === dec;
          fbHtml += '<button type="button" class="fbBtn" data-fid="' + esc(fid) + '" data-decision="' + dec + '" ' +
            'style="padding:1px 7px;font-size:11px;border-radius:999px;border:1px solid ' +
            (on ? '#2563eb' : '#d0d7de') + ';background:' + (on ? '#2563eb' : '#fff') +
            ';color:' + (on ? '#fff' : '#57606a') + '">' + label + '</button>';
        }
        fbHtml += '</div>';
      }
      const desJoined = (r.designators || []).join(',');
      const hasEda = !!(edaRoot() || IN_FRAME);
      let opsHtml = '<div class="issueops" style="margin-top:5px;display:flex;gap:4px;flex-wrap:wrap;align-items:center">';
      if(hasEda && desJoined){
        opsHtml += '<button type="button" class="edaLocBtn" data-kind="sch" data-des="' + esc(desJoined) + '" ' +
          'style="padding:1px 7px;font-size:11px;border:1px solid #c7d2fe;border-radius:4px;background:#eef2ff;color:#3730a3">定位原理图</button>';
        opsHtml += '<button type="button" class="edaLocBtn" data-kind="pcb" data-des="' + esc(desJoined) + '" ' +
          'style="padding:1px 7px;font-size:11px;border:1px solid #bbf7d0;border-radius:4px;background:#f0fdf4;color:#166534">定位 PCB</button>';
      }
      if(desJoined){
        opsHtml += '<button type="button" class="copyDesBtn" data-des="' + esc(desJoined) + '" ' +
          'style="padding:1px 7px;font-size:11px;border:1px solid #d0d7de;border-radius:4px;background:#fff;color:#57606a">复制位号</button>';
      }
      if(fid && !window.__EASY_DATA__){
        const waived = st && st.status === 'Waived';
        opsHtml += '<button type="button" class="waiveBtn" data-fid="' + esc(fid) + '" data-waive="' + (waived ? '0' : '1') + '" ' +
          'style="padding:1px 7px;font-size:11px;border:1px solid ' + (waived ? '#f59e0b' : '#d0d7de') + ';border-radius:4px;background:#fff;color:' + (waived ? '#b45309' : '#57606a') + '">' + (waived ? '恢复待处理' : '标记豁免') + '</button>';
      }
      opsHtml += '</div>';
      html += '<tr class="child"><td></td>' +
        '<td class="mono">' + esc(r.designators.join(', ')) + '</td>' +
        '<td>' + esc(r.message) + (r.row ? ' <span class="muted">· 行 ' + r.row + '</span>' : '') + stBadge + opsHtml + fbHtml + '</td>' +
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
  $('view').querySelectorAll('.fbBtn').forEach(btn => btn.onclick = (ev) => {
    ev.stopPropagation();
    if(btn.dataset.fid) sendFeedback(btn.dataset.fid, btn.dataset.decision);
  });
  $('view').querySelectorAll('.edaLocBtn').forEach(btn => btn.onclick = (ev) => {
    ev.stopPropagation();
    const des = (btn.dataset.des || '').split(',').map(x => x.trim()).filter(Boolean);
    locateInEda(des, btn.dataset.kind || 'sch');
  });
  $('view').querySelectorAll('.copyDesBtn').forEach(btn => btn.onclick = (ev) => {
    ev.stopPropagation();
    copyText(btn.dataset.des || '');
  });
  $('view').querySelectorAll('.waiveBtn').forEach(btn => btn.onclick = (ev) => {
    ev.stopPropagation();
    if(btn.dataset.fid) markIssueStatus(btn.dataset.fid, btn.dataset.waive === '1');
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
  const ai = S.data.ai || {};
  const rows = ai.rows || [];
  if(rows.length){
    // 结构化八列表：三档模式（回填 / 联网）统一按这张表展示，方便逐行核对
    let html = '<div class="airows"><table><thead><tr>' +
      '<th style="width:110px">位号</th><th style="width:80px">类别</th><th style="width:130px">检查项</th>' +
      '<th>发现</th><th style="width:200px">证据</th><th style="width:160px">风险</th>' +
      '<th style="width:200px">建议动作</th><th style="width:120px">人工确认</th></tr></thead><tbody>';
    for(const r of rows){
      html += '<tr>' +
        '<td class="mono">' + esc(r.designator) + '</td>' +
        '<td>' + esc(r.category) + '</td>' +
        '<td class="muted">' + esc(r.check) + '</td>' +
        '<td>' + esc(r.finding) + '</td>' +
        '<td class="muted">' + esc(r.evidence) + '</td>' +
        '<td>' + esc(r.risk) + '</td>' +
        '<td>' + esc(r.action) + '</td>' +
        '<td class="muted">' + esc(r.confirm) + '</td></tr>';
    }
    html += '</tbody></table></div>';
    if(ai.note) html += '<div class="foot" style="padding:0 18px 14px">' + esc(ai.note) + '</div>';
    $('view').innerHTML = html;
    return;
  }
  if(!ai.summary){
    $('view').innerHTML = '<div class="empty">当前模式没有 AI 复核内容。' +
      '切到「② AI 一键分析」再点「一键 AI 分析」，或切到「③ 自带 Key 联网」。</div>';
    return;
  }
  const note = ai.available ? '' : '<div class="foot">当前为本地规则摘要（未配置模型或调用失败）。</div>';
  $('view').innerHTML = '<div class="ai">' + mdToHtml(ai.summary) + note + '</div>';
}

/* ---------- 导出 ---------- */
/* 在 EDA 的 iframe 里：浏览器下载权限被收走（实测只落一个 .tmp），改用本机服务写盘 */
async function download(name, text){
  const root = (typeof edaRoot === 'function') ? edaRoot() : null;
  if(root && IN_FRAME){
    try{
      const r = await fetch('/api/save', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({name:name, text:text})});
      const d = await r.json();
      if(r.ok && d.path){ toast('已保存到 ' + d.path, 6000); return; }
      toast('保存失败：' + ((d && d.error) || r.status)); return;
    }catch(e){ /* 掉回浏览器下载 */ }
  }
  const blob = new Blob([text], {type: 'text/plain;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href), 1500);
}
/* 打开外链：EDA 里 window.open 会被拦，要用扩展 API 的 sys_Window.open */
function openUrl(url){
  const root = (typeof edaRoot === 'function') ? edaRoot() : null;
  if(root && root.sys_Window && typeof root.sys_Window.open === 'function'){
    try{ root.sys_Window.open(url, '_blank'); return true; }catch(e){}
  }
  try{ if(window.open(url, '_blank')) return true; }catch(e){}
  return false;
}
/* “关于 / 技术信息”中的 GitHub Issues / 邮箱链接：EDA 内用 sys_Window.open，普通浏览器保留默认链接行为 */
function extOpen(url){
  if(openUrl(url)) return false;
  return true;
}
function csvCell(v){ const s = String(v==null?'':v); return /[",\\n]/.test(s) ? '"' + s.replace(/"/g,'""') + '"' : s; }
$('expCsv').onclick = () => {
  if(!S.data){ toast('先做一次审计'); return; }
  const rows = [['级别','规则','位号','问题','建议','行号']];
  groups().forEach(g => g.rows.filter(match).forEach(r => rows.push([r.level, g.title, r.designators.join(' '), r.message, r.suggestion||r.action||'', r.row||''])));
  download('easybom-issues.csv', '\\ufeff' + rows.map(r => r.map(csvCell).join(',')).join('\\r\\n'));
};
$('expMd').onclick = () => {
  if(!S.data){ toast('先做一次审计'); return; }
  const c = S.data.counts;
  let md = '# EasyBOM 审计摘要\\n\\n- 来源：' + S.data.source + '\\n- 物料行：' + c.items +
           '\\n- Error：' + c.Error + '，Warning：' + c.Warning + '，Info：' + c.Info +
           '\\n- 规则集：' + S.data.ruleset + '\\n- 生成时间：' + S.data.generatedAt +
           (S.data.supply && S.data.supply.status ? '\\n- ' + S.data.supply.status : '') + '\\n\\n' +
           '| 级别 | 规则 | 条数 | 位号 |\\n|---|---|---|---|\\n';
  groups().forEach(g => { const rs = g.rows.filter(match); if(rs.length) md += '| ' + g.level + ' | ' + g.title + ' | ' + rs.length + ' | ' + rs.map(r=>r.designators.join(' ')).join(' ') + ' |\\n'; });
  download('easybom-summary.md', md);
};

/* ---------- 交互 ---------- */
$('drop').onclick = () => $('file').click();
$('file').onchange = (e) => { if(e.target.files[0]) runFile(e.target.files[0]); };
$('pickCpl').onclick = () => $('cplFile').click();
$('cplFile').onchange = (e) => { const f = e.target.files[0]; if(f) runCplFile(f); e.target.value = ''; };
if($('consCpl')) $('consCpl').onchange = (e) => { const f = e.target.files[0]; if(f) runCplFile(f); e.target.value = ''; };
if($('clearCpl')) $('clearCpl').onclick = () => clearActiveCpl();
$('pickVerifyCatalog').onclick = () => $('verifyCatalogFile').click();
$('verifyCatalogFile').onchange = (e) => { const f = e.target.files[0]; if(f) setVerifyCatalog(f); e.target.value = ''; };
$('verifyTemplate').onclick = async () => {
  try{
    const r = await fetch('/api/catalog/template?format=xlsx');
    const d = await r.json();
    if(r.ok && d.path) toast('参数目录模板已保存：' + d.path);
    else toast('模板生成失败：' + (d.error || r.status));
  }catch(e){ toast('模板生成失败：服务未响应'); }
};
$('pickVerifyParams').onclick = () => $('verifyParamsFile').click();
$('verifyParamsFile').onchange = (e) => { const f = e.target.files[0]; if(f) setVerifyParams(f); e.target.value = ''; };
$('runVerify').onclick = runParameterVerify;
$('verifyDownload').onclick = () => {
  if(!S.verify){ toast('先完成一次参数核对'); return; }
  download('easybom-verify.json', JSON.stringify(S.verify, null, 2));
};
['dragenter','dragover'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.add('hover'); }));
['dragleave','drop'].forEach(ev => $('drop').addEventListener(ev, e => { e.preventDefault(); $('drop').classList.remove('hover'); }));
// CPL 区也支持直接拖入文件；拖入即走与选择文件相同的“先失效旧结果、再验证”流程
if($('cplBox')){
  ['dragenter','dragover'].forEach(ev => $('cplBox').addEventListener(ev, e => { e.preventDefault(); $('cplBox').style.outline = '2px dashed #1668dc'; }));
  ['dragleave','drop'].forEach(ev => $('cplBox').addEventListener(ev, e => { e.preventDefault(); $('cplBox').style.outline = ''; }));
  $('cplBox').addEventListener('drop', e => {
    const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
    if(f) runCplFile(f);
  });
}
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

/* ---------- 在 EDA 扩展里：直接从当前工程取 BOM ----------
   为什么放在页面里而不是扩展的入口脚本里：EDA 主进程（https origin）发往
   127.0.0.1 的请求会被浏览器的私有网络策略拦掉，而这个 iframe 文档能正常访问，
   所以把「取 BOM + 提交审计」都放在页面里做，扩展只负责把窗口弹出来。 */
const IN_FRAME = (function(){ try { return window.top !== window; } catch(e){ return true; } })();

function decodeBomBuffer(buffer){
  const b = new Uint8Array(buffer);
  if(b.length >= 2 && b[0] === 0xFF && b[1] === 0xFE) return new TextDecoder('utf-16le').decode(b.subarray(2));
  if(b.length >= 2 && b[0] === 0xFE && b[1] === 0xFF) return new TextDecoder('utf-16be').decode(b.subarray(2));
  return new TextDecoder('utf-8').decode(b);
}
/* EDA 的 API 对象挂在哪个 window 上要看宿主怎么注入：可能是本窗口（扩展 iframe 被注入了
   eda）、也可能是父窗口或顶层窗口。三个位置都探一遍，取第一个带制表接口的。 */
function edaRoot(){
  const seen = [];
  const probes = [['window', function(){ return window; }],
                  ['parent', function(){ return window.parent; }],
                  ['top', function(){ return window.top; }]];
  for(const [label, get] of probes){
    try{
      const w = get();
      if(!w || !w.eda) continue;
      seen.push(label);
      if(w.eda.sch_ManufactureData || w.eda.pcb_ManufactureData) return w.eda;
    }catch(e){ /* 跨源或受限，跳过 */ }
  }
  if(seen.length){
    try{ return probes.find(p => p[0] === seen[0])[1]().eda; }catch(e){}
  }
  return null;
}

/* ---------- v0.5.3 EDA 点击定位：原理图/PCB 图元选择 + 缩放 ---------- */
async function copyText(text){
  try{
    if(navigator.clipboard && navigator.clipboard.writeText){
      await navigator.clipboard.writeText(text);
      toast('已复制位号：' + text);
      return;
    }
  }catch(e){}
  try{
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select(); document.execCommand('copy');
    document.body.removeChild(ta);
    toast('已复制位号：' + text);
  }catch(e){ toast('复制失败，请手动选中位号'); }
}
function compDesignator(comp){
  try{
    if(comp.getState_Designator) return String(comp.getState_Designator() || '').trim();
    return String(comp.designator || '').trim();
  }catch(e){ return ''; }
}
function compPrimitiveId(comp){
  try{
    if(comp.getState_PrimitiveId) return String(comp.getState_PrimitiveId() || '');
    return String(comp.primitiveId || '');
  }catch(e){ return ''; }
}
async function edaOpenAndWait(root, uuid){
  const ed = root && root.dmt_EditorControl;
  if(!ed || !ed.openDocument) return null;
  const tab = await ed.openDocument(uuid);
  if(tab && ed.activateDocument) { try{ await ed.activateDocument(tab); }catch(e){} }
  if(tab && ed.waitForDocumentReady) { try{ await ed.waitForDocumentReady(tab, 10000); }catch(e){} }
  return tab;
}
async function edaLocateDocs(root, kind){
  const info = await root.dmt_Project.getCurrentProjectInfo();
  const boards = (info && info.data) || [];
  const docs = [];
  for(const b of boards){
    if(kind === 'pcb'){
      if(b.pcb && b.pcb.uuid){
        docs.push({uuid:b.pcb.uuid, board:b.name || '', page:b.pcb.name || 'PCB', name:b.pcb.name || 'PCB'});
      }
    }else{
      const pages = (b.schematic && b.schematic.page) || [];
      for(const p of pages){
        if(p && p.uuid) docs.push({uuid:p.uuid, board:b.name || '', page:p.name || '', name:p.name || ''});
      }
    }
  }
  return docs;
}
function renderLocate(){
  const box = $('locateBox');
  if(!box) return;
  const loc = S.locate;
  if(!loc){ box.style.display = 'none'; box.innerHTML = ''; return; }
  box.style.display = 'block';
  const cands = loc.candidates || [];
  let html = '<div class="row" style="gap:8px;flex-wrap:wrap;align-items:center">' +
    '<b>EDA 定位</b><span class="muted">' + esc(loc.status || '') + '</span>' +
    '<span class="grow"></span><button id="locClose" style="padding:1px 8px">收起</button></div>';
  if(cands.length > 1){
    html += '<div style="display:flex;gap:5px;flex-wrap:wrap;margin-top:6px">';
    cands.slice(0, 24).forEach((c, i) => {
      const kindLabel = c.kind === 'pcb' ? 'PCB' : '原理图';
      html += '<button class="locCand" data-idx="' + i + '" style="padding:2px 8px;font-size:12px">' +
        esc(kindLabel + ' · ' + (c.board || '—') + ' / ' + (c.page || '—') + ' · ' + c.designator) + '</button>';
    });
    if(cands.length > 24) html += '<span class="muted">……共 ' + cands.length + ' 个候选</span>';
    html += '</div>';
  }
  box.innerHTML = html;
  const close = $('locClose');
  if(close) close.onclick = () => { S.locate = null; renderLocate(); };
  box.querySelectorAll('.locCand').forEach(btn => btn.onclick = () => jumpToLocateCandidate(parseInt(btn.dataset.idx, 10) || 0));
}
async function locateInEda(designators, kind){
  const root = edaRoot();
  if(!root){ toast('请从嘉立创 EDA 扩展里打开这个页面再定位'); return; }
  const targets = (designators || []).map(x => String(x).trim().toUpperCase()).filter(Boolean);
  if(!targets.length){ toast('这条问题没有位号'); return; }
  const compApi = kind === 'pcb' ? root.pcb_PrimitiveComponent : root.sch_PrimitiveComponent;
  const selectApi = kind === 'pcb' ? root.pcb_SelectControl : root.sch_SelectControl;
  if(!compApi || !selectApi || typeof compApi.getAll !== 'function'){
    toast('当前 EDA 版本不支持定位接口，请使用「复制位号」手动查找');
    return;
  }
  S.locate = {status:'正在查找 ' + targets.join(', ') + ' …', candidates:[], targets:targets, kind:kind};
  renderLocate();
  try{
    const docs = await edaLocateDocs(root, kind);
    if(!docs.length){
      S.locate.status = '当前工程没有可查找的' + (kind === 'pcb' ? ' PCB' : '原理图图页');
      renderLocate();
      return;
    }
    let cands = [];
    for(const doc of docs){
      try{
        const tab = await edaOpenAndWait(root, doc.uuid);
        const comps = await compApi.getAll();
        for(const c of (comps || [])){
          const d = compDesignator(c);
          if(d && targets.indexOf(d.toUpperCase()) >= 0){
            cands.push({
              designator: d, kind: kind, board: doc.board, page: doc.page,
              uuid: doc.uuid, tabId: tab, primitiveId: compPrimitiveId(c)
            });
          }
        }
      }catch(e){ /* 单页读取失败不阻断，其余页仍可查找 */ }
    }
    const seen = new Set();
    cands = cands.filter(c => {
      const k = [c.kind, c.uuid, c.primitiveId].join('|');
      if(seen.has(k)) return false;
      seen.add(k); return true;
    });
    S.locate = {status:'', targets:targets, kind:kind, candidates:cands};
    if(!cands.length){
      S.locate.status = '没在工程里找到 ' + targets.join(', ') + '：可能只存在于 BOM，或位号写法不同';
      renderLocate();
      toast(S.locate.status, 4200);
      return;
    }
    if(cands.length === 1){
      await jumpToLocateCandidate(0);
    }else{
      S.locate.status = '找到 ' + cands.length + ' 个同名位号，请在下方选择要定位的板子/图页';
      renderLocate();
    }
  }catch(e){
    S.locate = {status:'定位失败：' + (e && e.message ? e.message : e), targets:targets, kind:kind, candidates:[]};
    renderLocate();
    toast(S.locate.status, 4200);
  }
}
async function jumpToLocateCandidate(index){
  const loc = S.locate;
  const c = loc && (loc.candidates || [])[index];
  if(!c) return;
  const root = edaRoot();
  if(!root){ toast('EDA 接口不可用，请使用「复制位号」手动查找'); return; }
  const kind = c.kind || 'sch';
  const compApi = kind === 'pcb' ? root.pcb_PrimitiveComponent : root.sch_PrimitiveComponent;
  const selectApi = kind === 'pcb' ? root.pcb_SelectControl : root.sch_SelectControl;
  const ed = root.dmt_EditorControl;
  try{
    const tab = await edaOpenAndWait(root, c.uuid);
    const comps = await compApi.getAll();
    let target = null;
    for(const comp of (comps || [])){
      if(compDesignator(comp).toUpperCase() !== c.designator.toUpperCase()) continue;
      target = comp;
      if(!c.primitiveId || compPrimitiveId(comp) === c.primitiveId) break;
    }
    if(!target){ toast('已打开图页但没找到位号 ' + c.designator); return; }
    const pid = compPrimitiveId(target);
    try{ if(selectApi.clearSelected) selectApi.clearSelected(); }catch(e){}
    let ok = false;
    try{ ok = await selectApi.doSelectPrimitives([pid]); }catch(e){}
    if(ed && ed.zoomToSelectedPrimitives){ try{ await ed.zoomToSelectedPrimitives(tab); }catch(e){} }
    const where = (c.board || '—') + ' / ' + (c.page || '—');
    S.locate.status = (ok ? '已定位 ' : '已打开图页 ') + (kind === 'pcb' ? 'PCB' : '原理图') +
      '：' + where + ' · ' + c.designator;
    renderLocate();
    toast(S.locate.status, 3800);
  }catch(e){
    toast('定位失败：' + (e && e.message ? e.message : e));
  }
}
/* ---------- v0.6.2 工程实例快照、修改同步与增量复审 ---------- */
const ISSUE_STATUS_LABEL = {Open:'待处理', Resolved:'已解决', Changed:'已变化', Stale:'已过期', Removed:'已移除', Waived:'已豁免', Unverified:'未验证'};
function compGet(comp, prop, method){
  try{ if(comp && typeof comp[method] === 'function') return comp[method](); }catch(e){}
  try{ return comp ? comp[prop] : undefined; }catch(e){ return undefined; }
}
function compFootprintText(comp){
  let fp = compGet(comp, 'footprint', 'getState_Footprint');
  if(fp == null) fp = compGet(comp, 'package', 'getState_Package');
  if(!fp) return '';
  if(typeof fp === 'string') return fp;
  return String(fp.name || fp.title || fp.footprint || '');
}
function snapshotComponent(comp, kind){
  const designator = String(compDesignator(comp) || '').trim().toUpperCase();
  if(!designator) return null;
  let other = {};
  try{ other = compGet(comp, 'otherProperty', 'getState_OtherProperty') || {}; }catch(e){ other = {}; }
  const out = {
    designator: designator,
    componentId: compPrimitiveId(comp),
    value: String(compGet(comp, 'value', 'getState_Value') || other.Value || other.value || other['LCSC Part Name'] || (comp && comp.component && comp.component.name) || compGet(comp, 'name', 'getState_Name') || ''),
    footprint: compFootprintText(comp),
    addIntoBom: (function(){ const v = compGet(comp, 'addIntoBom', 'getState_AddIntoBom'); return (v === true || v === false) ? v : null; })(),
    mpn: String(compGet(comp, 'manufacturerId', 'getState_ManufacturerId') || other['Manufacturer Part'] || other.MPN || ''),
    manufacturer: String(compGet(comp, 'manufacturer', 'getState_Manufacturer') || other.Manufacturer || other['制造商'] || ''),
    supplier_pn: String(compGet(comp, 'supplierId', 'getState_SupplierId') || other['Supplier Part'] || other['供应商料号'] || '')
  };
  if(kind === 'pcb'){
    let layer = compGet(comp, 'layer', 'getState_Layer');
    if(String(layer) === '1') layer = 'Top'; else if(String(layer) === '2') layer = 'Bottom';
    out.layer = layer == null ? '' : String(layer);
    const x = compGet(comp, 'x', 'getState_X'); const y = compGet(comp, 'y', 'getState_Y');
    const rot = compGet(comp, 'rotation', 'getState_Rotation');
    if(typeof x === 'number') out.x = x; if(typeof y === 'number') out.y = y;
    if(typeof rot === 'number') out.rotation = rot;
  }
  return out;
}
async function collectProjectSnapshot(){
  const root = edaRoot();
  if(!root) throw new Error('请从嘉立创 EDA 扩展里打开这个页面再同步工程');
  const info = await root.dmt_Project.getCurrentProjectInfo() || {};
  const boards = [];
  for(const b of (info.data || [])){
    const outBoard = {
      boardId: b.uuid || b.name || '', name: b.name || 'BOARD', pages: [],
      pcb: {
        docId:(b.pcb && b.pcb.uuid) || '', name:(b.pcb && b.pcb.name) || 'PCB',
        uuid:(b.pcb && b.pcb.uuid) || '',
        components:[]
      }
    };
    // P0-01：与 EDA CLI 导出共用同一份坐标基准 JSON；只有存在 PCB 文档身份时才声明单位/基准，
    // 完全没有 PCB 的板保持未声明，由后端按交付任务判定是否适用坐标检查。
    if(outBoard.pcb.uuid){
      outBoard.pcb.unit = EDA_SNAPSHOT_BASIS_CONST.unit;
      outBoard.pcb.coordinate = Object.assign({}, EDA_SNAPSHOT_BASIS_CONST.pcbCoordinateBasis);
    }
    const pages = (b.schematic && b.schematic.page) || [];
    for(const p of pages){
      const outPage = {sheetId:p.uuid || '', name:p.name || 'PAGE', uuid:p.uuid || '', components:[]};
      try{
        await edaOpenAndWait(root, p.uuid);
        let comps = [];
        try{ comps = await root.sch_PrimitiveComponent.getAll(); }catch(e){ comps = []; }
        for(const c of (comps || [])){
          const ctype = String(compGet(c, 'componentType', 'getState_ComponentType') || '').toLowerCase();
          if(ctype === 'sheet') continue;
          const rc = snapshotComponent(c, 'sch');
          if(rc) outPage.components.push(rc);
        }
      }catch(e){ /* 单页失败不阻断其它页 */ }
      outBoard.pages.push(outPage);
    }
    if(outBoard.pcb.uuid){
      try{
        await edaOpenAndWait(root, outBoard.pcb.uuid);
        let pcomps = [];
        try{ pcomps = await root.pcb_PrimitiveComponent.getAll(); }catch(e){ pcomps = []; }
        for(const c of (pcomps || [])){
          const rc = snapshotComponent(c, 'pcb');
          if(rc) outBoard.pcb.components.push(rc);
        }
      }catch(e){ /* PCB 读取失败不阻断原理图实例 */ }
    }
    boards.push(outBoard);
  }
  return {
    schemaVersion: EDA_SNAPSHOT_BASIS_CONST.snapshotSchemaVersion,
    projectId: info.uuid || '', projectName: info.name || info.projectName || '',
    variant:'STANDARD', source: EDA_SNAPSHOT_BASIS_CONST.source,
    edaVersion: String(info.version || info.edaVersion || info.eda_version || ''),
    boards:boards
  };
}
async function edaBomRaw(){
  const root = edaRoot();
  if(!root) return null;
  const cands = [];
  try{ if(root.sch_ManufactureData) cands.push(root.sch_ManufactureData); }catch(e){}
  try{ if(root.pcb_ManufactureData) cands.push(root.pcb_ManufactureData); }catch(e){}
  for(const api of cands){
    try{
      const file = await api.getBomFile('BOM', 'csv');
      if(!file) continue;
      const text = decodeBomBuffer(await file.arrayBuffer());
      if(text && text.trim()) return text;
    }catch(e){}
  }
  return null;
}
function adoptProject(project, statusObj){
  if(project) S.project = project;
  const st = (statusObj && statusObj.statuses) || (project && project.issueStatuses) || S.issueStatuses || {};
  S.issueStatuses = st || {};
  renderProject();
}
function renderProject(){
  const box = $('projectBox');
  if(!box) return;
  const p = S.project || {};
  const isEda = !!edaRoot() || IN_FRAME;
  const syncBtn = $('syncProjectBtn'); const qBtn = $('quickRecheckBtn'); const fBtn = $('fullRecheckBtn');
  if(syncBtn) syncBtn.style.display = (!window.__EASY_DATA__ && isEda) ? '' : 'none';
  const report = p.changeReport || {};
  const changed = !!(report && report.changed) || !!p.stale;
  if(qBtn) qBtn.style.display = (changed && !window.__EASY_DATA__) ? '' : 'none';
  if(fBtn) fBtn.style.display = (changed && !window.__EASY_DATA__) ? '' : 'none';
  box.classList.toggle('stale', !!p.stale);
  const out = $('projectOut');
  if(!out) return;
  if(!p.projectName && !p.snapshotDigest && !p.instanceSummary){
    out.className = 'pout muted';
    out.textContent = '审计后点击「刷新工程快照」可建立实例索引并检测工程修改；单文件/静态快照模式不会读取 EDA 工程。';
    return;
  }
  const s = p.instanceSummary || {};
  const counts = p.issueStatusCounts || {};
  const statusText = Object.keys(counts).map(k => (ISSUE_STATUS_LABEL[k] || k) + ' ' + counts[k]).join(' · ');
  let html = '<div>工程：<b>' + esc(p.projectName || '—') + '</b> · 实例 ' + (s.instanceCount || 0) +
    ' 个（原理图 ' + (s.schematicComponentCount || 0) + ' / PCB ' + (s.pcbComponentCount || 0) + '）' +
    (s.boardCount ? ' · 板 ' + s.boardCount : '') +
    ((s.ambiguousDesignators || []).length ? ' · <span style="color:#b45309">歧义位号 ' + esc(s.ambiguousDesignators.join(', ')) + '</span>' : '') +
    (statusText ? ' · 问题状态：' + esc(statusText) : '') + '</div>';
  if(p.stale){
    html += '<div style="margin-top:4px;color:#b45309"><b>工程已修改：</b>' +
      esc(p.changeSummary || report.summary || '检测到工程器件变化') +
      '。当前问题清单仍基于修改前数据（Stale），请选择「重新核对相关器件」或「全量重新审计」。</div>';
  }else if(report && report.baseline){
    html += '<div class="muted" style="margin-top:4px">已建立工程实例基线：' + esc(p.changeSummary || '快照未变化') + '</div>';
  }else if(p.changeSummary && !p.stale){
    html += '<div class="muted" style="margin-top:4px">' + esc(p.changeSummary) + '</div>';
  }
  out.className = 'pout';
  out.innerHTML = html;
}
async function syncProjectSnapshot(silent){
  if(S.recheckBusy) return null;
  const root = edaRoot();
  if(!root){ if(!silent) toast('请从嘉立创 EDA 扩展里打开这个页面再同步工程'); renderProject(); return null; }
  S.recheckBusy = true;
  const btn = $('syncProjectBtn'); if(btn){ btn.disabled = true; btn.textContent = '正在扫描工程…'; }
  try{
    const snapshot = await collectProjectSnapshot();
    const resp = await fetch('/api/project/snapshot', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({snapshot:snapshot})});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('工程快照同步失败：' + (d.error || resp.status)); return null; }
    if(d.project) S.project = d.project;
    adoptProject(d.project, d.issueStatuses);
    renderProdSummary();
    if(d.cplInvalidated){
      // P0-03：换/改 PCB 快照后旧 CPL 通过状态和旧预检/一致性结果立即失效，界面变黄等待重验
      S.cpl = null; S.preflight = null; S.consistency = null;
      if($('cplOut')){ $('cplOut').className = 'cplout muted'; $('cplOut').textContent = 'PCB 布局/工程快照已变化，旧贴片坐标验证已失效，请重新上传并验证 CPL 坐标后重新预检。'; }
      if($('activeCplLabel')) $('activeCplLabel').textContent = '旧 CPL 已失效，等待重新验证';
      renderPreflight(); renderConsistency(); renderProdSummary();
      toast('PCB 工程快照已变化：旧 CPL 通过状态已失效，请重新验证贴片坐标', 5200);
    }
    if(d.stale){
      toast(d.changeSummary || '检测到工程修改，当前审计结果已过期', 4200);
    }else if(!silent){
      toast(d.changeReport && d.changeReport.baseline ? '已建立工程实例基线' : '工程快照已同步，未发现修改');
    }
    return d;
  }catch(e){
    if(!silent) toast('工程快照同步失败：' + (e && e.message ? e.message : e));
    return null;
  }finally{
    S.recheckBusy = false;
    if(btn){ btn.disabled = false; btn.textContent = '刷新工程快照'; }
    renderProject();
  }
}
async function recheckProject(mode){
  if(S.recheckBusy) return;
  S.recheckBusy = true;
  const qBtn = $('quickRecheckBtn'); const fBtn = $('fullRecheckBtn');
  if(qBtn) qBtn.disabled = true; if(fBtn) fBtn.disabled = true;
  try{
    const req = {mode: mode};
    if(mode === 'affected' && S.project && S.project.changeReport){
      req.designators = S.project.changeReport.affectedDesignators || [];
    }
    if(edaRoot()){
      const bomText = await edaBomRaw();
      if(bomText) req.bomText = bomText;
      try{ req.snapshot = await collectProjectSnapshot(); }catch(e){}
    }
    const resp = await fetch('/api/project/recheck', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(req)});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('重新核对失败：' + (d.error || resp.status), 4200); return; }
    if(d.project) S.project = d.project;
    apply(d);
    adoptProject(d.project, d.issueStatuses);
    const rc = d.recheck || {};
    if(rc.mode === 'affected'){
      toast('已重核 ' + ((rc.affectedDesignators || []).join(', ') || '相关器件') + '：问题 ' + rc.issueCount + ' 条，新增 ' + (rc.newIssueCount || 0) + '，已解决 ' + (rc.resolvedIssueCount || 0) + (rc.consistentWithFull ? '' : '（已回退全量）'), 5200);
    }else{
      toast('已全量重新审计：问题 ' + rc.issueCount + ' 条（Error ' + rc.errorCount + ' / Warning ' + rc.warningCount + '）', 4200);
    }
  }catch(e){
    toast('重新核对失败：' + (e && e.message ? e.message : e), 4200);
  }finally{
    S.recheckBusy = false;
    if(qBtn) qBtn.disabled = false; if(fBtn) fBtn.disabled = false;
    renderProject();
    if(S.tab === 'issues' && S.data) renderIssues();
  }
}
/* v0.6.7 人工复核闭环：豁免不能只是一个点击，必须留下“说明 + 批准人”。
   旧实现只发送 findingId/status，后端规范化时会把这种记录判为缺少批准人（无效），
   预检仍停留在 REVIEW。这里用页内模态框收集这两项，提交仍走原有 /api/issue-status，
   由后端继续做作用域、有效期、批准状态等校验，不在前端绕过任何生产资格规则。 */
function openWaiverDialog(fid){
  const oldDlg = $('waiveDlg'); if(oldDlg) oldDlg.remove();
  const st = (S.issueStatuses || {})[fid] || {};
  const desTxt = (st.designators || []).join(', ') || '—';
  const mask = document.createElement('div');
  mask.id = 'waiveDlg';
  mask.style.cssText = 'position:fixed;inset:0;background:rgba(15,23,42,.45);z-index:9999;display:flex;align-items:center;justify-content:center;padding:18px';
  /* 注意：页面是普通 Python 字符串常量，这里不要写 \' 转义；CSS 多词字体名不加引号即可。 */
  mask.innerHTML = '<div style="width:min(560px,96vw);background:#fff;border-radius:12px;padding:18px 20px;box-shadow:0 18px 50px rgba(0,0,0,.25);font:14px/1.6 -apple-system,Segoe UI,Microsoft YaHei,sans-serif">'
    + '<h3 style="margin:0 0 6px">人工复核豁免</h3>'
    + '<div style="color:#4b5563;margin-bottom:10px">问题位号：<b style="font-family:Consolas,monospace">' + esc(desTxt) + '</b> · 规则：<code>' + esc(st.rule || fid) + '</code></div>'
    + '<div style="padding:8px 10px;background:#f8fafc;border:1px solid #e5e7eb;border-radius:8px;margin-bottom:12px">' + esc(st.message || '') + '</div>'
    + '<label style="display:block;margin-bottom:4px"><b>批准人</b>（必填）</label>'
    + '<input id="waiveApprover" type="text" maxlength="80" placeholder="例如：张三（设计人/项目负责人）" style="width:100%;padding:8px 10px;border:1px solid #d0d7de;border-radius:8px;font:inherit;margin-bottom:10px">'
    + '<label style="display:block;margin-bottom:4px"><b>豁免说明</b>（必填，写明确认依据）</label>'
    + '<textarea id="waiveNote" maxlength="500" placeholder="例如：个人打样、按参数人工选型，暂无厂家料号；确认接受并自行核对规格" style="width:100%;min-height:82px;padding:8px 10px;border:1px solid #d0d7de;border-radius:8px;font:14px/1.6 inherit;resize:vertical"></textarea>'
    + '<div id="waiveErr" style="display:none;color:#b91c1c;margin-top:8px"></div>'
    + '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px">'
    + '<button type="button" id="waiveCancel">取消</button>'
    + '<button type="button" class="primary" id="waiveConfirm">确认豁免并留痕</button></div></div>';
  document.body.appendChild(mask);
  const close = () => { try{ mask.remove(); }catch(e){} };
  mask.addEventListener('click', (ev) => { if(ev.target === mask) close(); });
  if($('waiveCancel')) $('waiveCancel').onclick = close;
  if($('waiveConfirm')) $('waiveConfirm').onclick = async () => {
    const approver = String(($('waiveApprover') && $('waiveApprover').value) || '').trim();
    const note = String(($('waiveNote') && $('waiveNote').value) || '').trim();
    const err = $('waiveErr');
    if(!approver || !note){
      if(err){ err.style.display = 'block'; err.textContent = '批准人与豁免说明都必须填写，否则后端不会把该豁免视为有效。'; }
      return;
    }
    const btn = $('waiveConfirm'); if(btn){ btn.disabled = true; btn.textContent = '保存中…'; }
    try{
      const resp = await fetch('/api/issue-status', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({findingId:fid, status:'waived', note:note, approvedBy:approver})});
      const d = await resp.json().catch(() => ({}));
      if(!resp.ok || d.error){ throw new Error(d.error || ('HTTP ' + resp.status)); }
      adoptProject(d.project, d.issueStatuses);
      if(S.tab === 'issues' && S.data) renderIssues();
      // 豁免记录写入后旧预检已不代表当前会话，清空结果并提示重新预检，避免页面继续展示过期 REVIEW
      if(S.preflight){ S.preflight = null; renderPreflight(); renderProdSummary(); }
      close();
      toast('已记录人工豁免（批准人：' + approver + '），请点击「重新预检」确认最新状态');
    }catch(e){
      if(btn){ btn.disabled = false; btn.textContent = '确认豁免并留痕'; }
      if(err){ err.style.display = 'block'; err.textContent = '保存失败：' + (e && e.message ? e.message : e); }
    }
  };
  const ap = $('waiveApprover'); if(ap) ap.focus();
}
async function markIssueStatus(fid, waived){
  // 标记豁免先收集“批准人 + 说明”，不再发送必然无效的裸豁免请求
  if(waived){ openWaiverDialog(fid); return; }
  try{
    const resp = await fetch('/api/issue-status', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({findingId:fid, status:'open'})});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('状态保存失败：' + (d.error || resp.status)); return; }
    adoptProject(d.project, d.issueStatuses);
    if(S.tab === 'issues' && S.data) renderIssues();
    if(S.preflight){ S.preflight = null; renderPreflight(); renderProdSummary(); }
    toast('已恢复待处理，旧预检结果已失效');
  }catch(e){ toast('状态保存失败：' + (e && e.message ? e.message : e)); }
}
if($('syncProjectBtn')) $('syncProjectBtn').onclick = () => syncProjectSnapshot(false);
if($('quickRecheckBtn')) $('quickRecheckBtn').onclick = () => recheckProject('affected');
if($('fullRecheckBtn')) $('fullRecheckBtn').onclick = () => recheckProject('full');
if($('runConsistency')) $('runConsistency').onclick = () => runConsistencyCheck();
if($('runPreflight')) $('runPreflight').onclick = () => runPreflight();

/* ---------- v0.6.4 打样前一键检查：交付状态 + 分场景模板 + 检查清单 ---------- */
function renderPreflight(){
  const out = $('preOut'); if(!out) return;
  const r = S.preflight;
  if(!r){
    out.className = 'pout2 muted';
    out.textContent = '点击后自动复用当前 BOM、EDA 工程快照、最近一次参数核对与供应链结果；缺少的必需资料会记入 INCOMPLETE，不会当作通过。';
    return;
  }
  const c = r.conclusion || {};
  const status = c.status || r.status || '';
  const eligible = r.productionEligible === true;
  const elig = r.productionEligibility || {};
  const eligReasons = (r.blockingReasons || elig.blockingReasons || []);
  let html = '<div class="row" style="gap:10px;flex-wrap:wrap;align-items:center">'
    + '<b class="st-' + esc(status) + '">' + esc(status) + '</b>'
    + '<span>' + esc(c.summary || r.summary || '') + '</span>'
    + '<span class="muted">已完成必需检查 ' + esc(c.completedRequired || 0) + ' / ' + esc(c.totalRequired || 0) + '</span>'
    + '<span class="badge ' + (eligible ? 'Info' : 'Warning') + '" id="preEligBadge">' + (eligible ? '可导出正式生产包' : '不可导出正式生产包') + '</span>'
    + '<span class="grow"></span>'
    + '<button id="preDlJson">下载 JSON</button><button id="preDlMd">下载 Markdown</button>'
    + '<button class="primary" id="preDlPkgProd" title="对外生产交付包：不含内部价格/采购历史/审核记录">导出生产交付包</button>'
    + '<button id="preDlPkgInt" title="内部审计包：BLOCKED 也可导出用于诊断，含内部记录与完整证据链">导出内部审计包</button></div>';
  const taskLabel = {smt_assembly:'SMT 贴片生产（必须完成坐标校验）', bom_procurement:'仅采购 BOM（不要求贴片坐标）', manual_assembly:'人工装配（不要求自动贴片坐标）'}[r.deliveryTask] || r.deliveryTask || '未识别';
  html += '<div class="muted" style="margin-top:4px">交付场景：' + esc(r.profileLabel || r.profile || '') + ' · 交付任务：' + esc(taskLabel) + ' · 同时存在状态：' + esc((c.states || []).join(', ')) + '</div>';
  if(!eligible && eligReasons.length){
    html += '<div style="margin-top:4px"><b>正式生产资格阻断：</b>' + esc(eligReasons.slice(0, 5).join('；')) + '</div>';
  }
  const sv = r.cplSnapshotValidation || {};
  html += '<div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px"><b style="font-weight:600">PCB↔CPL 坐标：</b>' + snapshotStateHtml(sv) + '</div>';
  const list = r.checklist || [];
  if(list.length){
    html += '<table style="margin-top:8px"><thead><tr><th>检查项</th><th>必需</th><th>状态</th><th>说明</th></tr></thead><tbody>';
    list.forEach(chk => {
      html += '<tr><td>' + esc(chk.label || chk.key || '') + '</td><td>' + (chk.required ? '是' : '否') + '</td><td>' + esc(chk.status || '') + '</td><td>' + esc(chk.message || '') + '</td></tr>';
    });
    html += '</tbody></table>';
  }
  const blocking = r.blockingItems || [];
  if(blocking.length){
    html += '<div style="margin-top:8px"><b>阻塞问题（' + blocking.length + '）</b><ul style="margin:4px 0 0 18px;padding:0">';
    blocking.slice(0, 30).forEach(it => {
      const refs = Array.isArray(it.designators) ? it.designators.join(', ') : (it.designators || '');
      html += '<li>[' + esc(it.level || '') + '] ' + esc(it.rule || '') + ' ' + esc(refs) + '：' + esc(it.message || '') + '</li>';
    });
    html += '</ul>' + (blocking.length > 30 ? '<div class="muted">仅显示前 30 条，完整内容请下载 JSON。</div>' : '') + '</div>';
  }
  const review = r.reviewItems || [];
  if(review.length){
    html += '<div style="margin-top:6px"><b>待确认事项（' + review.length + '）</b><ul style="margin:4px 0 0 18px;padding:0">';
    review.slice(0, 20).forEach(it => {
      const refs = Array.isArray(it.designators) ? it.designators.join(', ') : (it.designators || '');
      html += '<li>[' + esc(it.level || '') + '] ' + esc(it.rule || '') + ' ' + esc(refs) + '：' + esc(it.message || '') + '</li>';
    });
    html += '</ul>' + (review.length > 20 ? '<div class="muted">仅显示前 20 条，完整内容请下载 JSON。</div>' : '') + '</div>';
  }
  if((r.actions || []).length){
    html += '<div class="muted" style="margin-top:6px">下一步：' + esc(r.actions.join('；')) + '</div>';
  }
  if(r.disclaimer) html += '<div class="muted" style="margin-top:6px">' + esc(r.disclaimer) + '</div>';
  out.className = 'pout2'; out.innerHTML = html;
  if($('preDlJson')) $('preDlJson').onclick = () => downloadTextFile('easybom-preflight.json', JSON.stringify(r, null, 2), 'application/json;charset=utf-8');
  if($('preDlMd')) $('preDlMd').onclick = () => downloadTextFile('easybom-preflight.md', r.markdown || ('# EasyBOM 打样前检查报告' + String.fromCharCode(10, 10) + JSON.stringify(r, null, 2)), 'text/markdown;charset=utf-8');
  if($('preDlPkgProd')){
    $('preDlPkgProd').onclick = () => downloadDeliveryPackage('production');
    // 前端禁用只是体验；后端 /api/package 仍强制同一资格规则
    $('preDlPkgProd').disabled = !eligible;
    if(!eligible) $('preDlPkgProd').title = '不满足正式生产交付条件：' + eligReasons.slice(0, 3).join('；');
  }
  if($('preDlPkgInt')) $('preDlPkgInt').onclick = () => downloadDeliveryPackage('internal');
  renderProdSummary();
}
/* v0.6.7 第六轮：轻量新手 5 步指引（随状态自动更新；非 SMT 任务不强制 CPL） */
function renderGuide(){
  const el = $('guideSteps'); if(!el) return;
  const hasBom = !!(S.data && S.data.counts);
  const hasProject = !!(S.project && (S.project.projectName || S.project.snapshotDigest || S.project.instanceSummary));
  const hasCpl = !!(S.cpl && (S.cpl.cpl || S.cpl.cplFileName));
  const hasPre = !!S.preflight;
  const nonSmt = S.preflight && S.preflight.requiresCoordinateValidation === false;
  const profSel = $('preProfile'); const prof = profSel ? profSel.value : '';
  const maybeNonSmt = prof === 'personal' || prof === 'offline';
  const done = (ok, txt) => '<span style="white-space:nowrap">' + (ok ? '✅ ' : '⬜ ') + esc(txt) + '</span>';
  const parts = [
    done(hasBom, '① 导入 BOM'),
    done(hasProject, '② 同步当前工程'),
    done(hasCpl, '③ 上传贴片坐标' + ((nonSmt || (maybeNonSmt && !hasCpl)) ? '（非 SMT 可跳过）' : '')),
    done(hasPre, '④ 运行打样前检查'),
    done(!!(hasPre && S.preflight.productionEligible === true), '⑤ 导出交付资料' + (hasPre && !S.preflight.productionEligible ? '（当前仅可导出内部审计包）' : '')),
  ];
  el.innerHTML = parts.join(' <span class="muted">→</span> ');
}
/* P2-02 / 第六轮：顶部统一生产状态摘要（字段与后端 instanceSummary 对齐；突出差异与下一步） */
function renderProdSummary(){
  const stateEl = $('sumProdState'), body = $('prodSummaryBody');
  if(!stateEl || !body) return;
  const r = S.preflight || null;
  const proj = (S.project && (S.project.projectName || S.project.projectId)) ? (S.project.projectName || S.project.projectId) : '未同步工程';
  const hasProject = !!(S.project && (S.project.projectName || S.project.projectId || S.project.snapshotDigest || S.project.instanceSummary));
  const hasCpl = !!(S.cpl && (S.cpl.cpl || S.cpl.cplFileName));
  const sum = (S.project && S.project.instanceSummary) || {};
  // 优先使用后端真实字段；保留旧字段名仅作兼容，不再把对象/数组误显示为“块/实例”
  const firstNum = (...vals) => { for(const v of vals){ if(typeof v === 'number' && isFinite(v)) return v; } return null; };
  const boardCount = firstNum(sum.boardCount, sum.pcbCount, sum.pcb, Array.isArray(sum.boards) ? sum.boards.length : null);
  const pcbComp = firstNum(sum.pcbComponentCount, sum.pcbComponents, sum.pcbComponentTotal);
  const schComp = firstNum(sum.schematicComponentCount, sum.schematicComponents, sum.schComponentCount);
  const instCount = firstNum(sum.instanceCount, sum.instances);
  const boardNames = ((S.project && S.project.boardNames) || []).filter(Boolean);
  const boardNameText = boardNames.length ? ('（' + boardNames.slice(0, 3).join('、') + (boardNames.length > 3 ? ' 等' : '') + '）') : '';
  const status = r ? (r.status || '') : '未预检';
  stateEl.textContent = status;
  stateEl.className = 'badge ' + (status === 'PASS' && r && r.productionEligible ? 'Info' : (status === 'BLOCKED' ? 'Error' : (status === 'REVIEW' ? 'Warning' : 'muted')));
  const sv = (r && r.cplSnapshotValidation) || (S.cpl && S.cpl.cplSnapshotValidation) || {};
  const st = String(sv.status || '').toUpperCase();
  const mark = st === 'PASSED' ? '✅' : (st === 'FAILED' || st === 'UNVERIFIED' ? '❌' : '➖');
  const coordText = st === 'PASSED' ? ('已比对 ' + (sv.compared || 0) + ' 个位号，匹配 ' + (sv.matched || 0))
    : (st === 'FAILED' ? ('不一致 ' + (sv.mismatched || 0) + ' 个：' + (sv.mismatchedDesignators || []).slice(0, 5).join(', '))
    : (st === 'UNVERIFIED' ? '尚未完成验证（未执行坐标比较）' : '未验证 / 不适用'));
  const activeName = S.cplUploadingName ? ('正在验证 ' + S.cplUploadingName + '（旧结果已失效）')
    : ((S.cpl && (S.cpl.cplFileName || S.cpl.cpl)) || '未上传 CPL');
  const profNow = ($('preProfile') && $('preProfile').value) || '';
  const cplOptional = profNow === 'personal' || profNow === 'offline';
  let next;
  if(r && (r.actions || []).length) next = r.actions.join('；');
  else if(r) next = '按预检阻塞项补齐/修复后重新预检';
  else if(!S.data || !S.data.counts) next = '先导入 BOM（CSV/Excel），再同步当前工程';
  else if(!hasProject) next = '同步当前工程快照（或上传工程快照 JSON）';
  else if(!hasCpl && !cplOptional) next = '上传贴片坐标文件（CPL）后点击“重新预检”';
  else next = '点击“重新预检”确认交付资格；预检通过前不能导出正式生产包';
  // 关键错误直接给出坐标偏差数值/位号，不用展开 JSON 才能看到
  const svIssues = (sv.issues || []).filter(i => i && (i.severity === 'error' || i.code === 'position_mismatch' || i.code === 'rotation_mismatch' || i.code === 'layer_mismatch'));
  const keyIssue = svIssues.length ? String(svIssues[0].message || svIssues[0].designator || '') : '';
  let detailHtml = '';
  if(st === 'FAILED' && keyIssue){
    detailHtml += '<div style="margin-top:4px;overflow-wrap:anywhere"><b>坐标差异详情：</b>' + esc(keyIssue) +
      (svIssues.length > 1 ? '（另有 ' + (svIssues.length - 1) + ' 项，详见预检报告）' : '') + '</div>';
  }
  if(r && r.productionEligible !== true){
    const reasons = (r.blockingReasons || (r.productionEligibility && r.productionEligibility.blockingReasons) || []);
    if(reasons.length) detailHtml += '<div style="margin-top:4px;overflow-wrap:anywhere"><b>阻断原因：</b>' + esc(reasons.slice(0, 3).join('；')) + '</div>';
  }
  body.innerHTML = '<div class="row" style="gap:10px;flex-wrap:wrap;overflow-wrap:anywhere">'
    + '<span>工程：<b>' + esc(proj) + '</b></span>'
    + '<span>板卡：<b>' + (boardCount == null ? '—' : esc(String(boardCount)) + ' 块') + '</b>' + esc(boardNameText) + '</span>'
    + '<span>PCB 器件：<b>' + (pcbComp == null ? '—' : esc(String(pcbComp))) + '</b></span>'
    + '<span>原理图器件：<b>' + (schComp == null ? '—' : esc(String(schComp))) + '</b></span>'
    + '<span>实例：<b>' + (instCount == null ? '—' : esc(String(instCount))) + '</b></span>'
    + '<span>当前 CPL：<b>' + esc(activeName) + '</b></span>'
    + '<span>' + mark + ' 坐标：' + esc(coordText) + '</span>'
    + '<span>预检：<b>' + esc(status) + '</b></span>'
    + '<span>正式生产资格：<b>' + (r ? (r.productionEligible ? '可导出' : '不可导出') : '不可导出（尚未预检）') + '</b></span>'
    + '</div>' + detailHtml
    + '<div style="margin-top:4px;overflow-wrap:anywhere">下一步：' + esc(next) + '</div>';
  if($('sumPkgProd')){
    $('sumPkgProd').disabled = !(r && r.productionEligible === true);
    $('sumPkgProd').title = r && r.productionEligible === true ? '' : '未满足正式生产资格；请先预检并修复阻断项，或导出内部审计包';
  }
  if($('sumPreBtn')) $('sumPreBtn').onclick = () => runPreflight();
  if($('sumPkgProd')) $('sumPkgProd').onclick = () => downloadDeliveryPackage('production');
  if($('sumPkgInt')) $('sumPkgInt').onclick = () => downloadDeliveryPackage('internal');
  renderGuide();
}
if($('preProfile')) $('preProfile').onchange = () => {
  // 任务/交付场景改变后旧预检不能沿用，必须明确重新预检
  if(S.preflight){ S.preflight = null; renderPreflight(); renderProdSummary(); toast('交付场景已变更，旧预检结果已失效，请重新预检', 3600); }
  else renderProdSummary();
};
async function collectPreflightRequest(){
  const req = {profile: ($('preProfile') && $('preProfile').value) || 'smt', useLatestVerify: true};
  const snapInput = $('consSnapshot');
  if(snapInput && snapInput.files && snapInput.files[0]){
    try{ req.snapshot = JSON.parse(await fileToText(snapInput.files[0])); }
    catch(e){ throw new Error('工程快照 JSON 解析失败：' + (e && e.message ? e.message : e)); }
  }else if(edaRoot()){
    try{ req.snapshot = await collectProjectSnapshot(); }catch(e){ /* 由服务端复用会话快照或标记缺失 */ }
  }
  const pcbInput = $('consPcb');
  if(pcbInput && pcbInput.files && pcbInput.files[0]){
    req.pcbFileBase64 = await fileToB64(pcbInput.files[0]); req.pcbName = pcbInput.files[0].name;
  }
  // P0-03：预检/打包不再直接读取 consCpl 文件输入框，统一由服务端活动 CPL（pickCpl / consCpl 上传时已登记）提供，
  // 避免 pickCpl 一个文件、consCpl 另一个文件造成“检查的是新文件，最后导出的是旧文件”。
  const catInput = $('consCatalog');
  if(catInput && catInput.files && catInput.files[0]){
    req.catalogFileBase64 = await fileToB64(catInput.files[0]); req.catalogName = catInput.files[0].name;
  }
  const apprInput = $('preApproved');
  if(apprInput && apprInput.files && apprInput.files[0]){
    try{ req.approved = JSON.parse(await fileToText(apprInput.files[0])); }
    catch(e){ throw new Error('批准物料 JSON 解析失败：' + (e && e.message ? e.message : e)); }
  }
  const chgInput = $('preChangeRecord');
  if(chgInput && chgInput.files && chgInput.files[0]){
    try{ req.changeRecord = JSON.parse(await fileToText(chgInput.files[0])); }
    catch(e){ throw new Error('变更记录 JSON 解析失败：' + (e && e.message ? e.message : e)); }
  }
  const prevInput = $('prePrevBom');
  if(prevInput && prevInput.files && prevInput.files[0]){
    req.previousBomText = await fileToText(prevInput.files[0]);
    req.previousBomName = prevInput.files[0].name;
  }
  return req;
}
async function downloadDeliveryPackage(mode){
  if(S.pkgBusy) return;
  S.pkgBusy = true;
  const prodBtn = $('preDlPkgProd'), intBtn = $('preDlPkgInt');
  const activeBtn = mode === 'internal' ? intBtn : prodBtn;
  if(prodBtn) prodBtn.disabled = true;
  if(intBtn) intBtn.disabled = true;
  if(activeBtn) activeBtn.textContent = '生成中…';
  try{
    const req = await collectPreflightRequest();
    req.mode = mode;
    const resp = await fetch('/api/package', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(req)});
    if(!resp.ok){
      const d = await resp.json().catch(() => ({}));
      throw new Error(d.error || ('HTTP ' + resp.status));
    }
    const blob = await resp.blob();
    const fname = resp.headers.get('X-EasyBOM-Filename') || ('EasyBOM_' + mode + '.zip');
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = fname;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => { try{ URL.revokeObjectURL(url); }catch(e){} }, 1500);
    toast('已生成' + (mode === 'internal' ? '内部工程完整包' : '对外生产交付包') + '：' + fname, 4500);
  }catch(e){
    toast('生成交付包失败：' + (e && e.message ? e.message : e), 4500);
  }finally{
    S.pkgBusy = false;
    if(prodBtn){ prodBtn.disabled = false; prodBtn.textContent = '导出生产交付包'; }
    if(intBtn){ intBtn.disabled = false; intBtn.textContent = '导出内部完整包'; }
  }
}
async function runPreflight(){
  if(S.preBusy) return;
  if(S.cplUploadingName){ toast('坐标文件仍在验证，请等待完成后再预检'); return; }
  S.preBusy = true;
  const btn = $('runPreflight'); if(btn){ btn.disabled = true; btn.textContent = '检查中…'; }
  try{
    const req = await collectPreflightRequest();
    const resp = await fetch('/api/preflight', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(req)});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error) throw new Error(d.error || ('HTTP ' + resp.status));
    S.preflight = d; renderPreflight(); renderProdSummary();
    toast('打样前检查：' + (d.status || '') + (d.productionEligible ? '（满足正式生产资格）' : '（不满足正式生产资格）') + ' — ' + (d.summary || ''), 4500);
  }catch(e){
    toast('打样前检查失败：' + (e && e.message ? e.message : e), 4500);
  }finally{
    S.preBusy = false;
    if(btn){ btn.disabled = false; btn.textContent = '开始打样前检查'; }
  }
}

/* ---------- v0.6.3 多源工程一致性：原理图 / PCB / BOM / CPL / 采购核对 ---------- */
function fileToText(file){
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => resolve(String(fr.result || ''));
    fr.onerror = () => reject(fr.error || new Error('读取文件失败'));
    fr.readAsText(file, 'utf-8');
  });
}
function fileToB64(file){
  return new Promise((resolve, reject) => {
    const fr = new FileReader();
    fr.onload = () => {
      const s = String(fr.result || '');
      const i = s.indexOf(',');
      resolve(i >= 0 ? s.slice(i + 1) : s);
    };
    fr.onerror = () => reject(fr.error || new Error('读取文件失败'));
    fr.readAsDataURL(file);
  });
}
function consCellClass(v){
  if(v === '✓') return 'cell-ok';
  if(v === '✗') return 'cell-x';
  if(v === '?') return 'cell-q';
  return 'cell-na';
}
function downloadTextFile(name, text, mime){
  const blob = new Blob([text], {type: mime || 'text/plain;charset=utf-8'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => { try{ URL.revokeObjectURL(a.href); }catch(e){} }, 1500);
}
function renderConsistency(){
  const out = $('consOut'); if(!out) return;
  const r = S.consistency;
  if(!r){
    out.className = 'cout muted';
    out.textContent = '未上传工程快照时，若在嘉立创 EDA 内打开本页会自动读取当前工程；PCB/CPL/目录不提供时相关规则记入“未执行”，不会显示为通过。';
    return;
  }
  const c = r.conclusion || {}; const cnt = r.counts || {};
  let html = '<div class="row" style="gap:10px;flex-wrap:wrap;align-items:center">'
    + '<b class="st-' + esc(c.status || '') + '">' + esc(c.status || '') + '</b>'
    + '<span>' + esc(c.summary || '') + '</span>'
    + '<span class="muted">Error ' + esc(cnt.Error || 0) + ' · Warning ' + esc(cnt.Warning || 0) + ' · Info ' + esc(cnt.Info || 0) + '</span>'
    + '<span class="grow"></span>'
    + '<button id="consDlJson">下载 JSON</button><button id="consDlMd">下载 Markdown</button></div>';
  html += '<div class="muted" style="margin-top:4px">模板：' + esc(r.profileLabel || r.profile || '') + ' · 已执行规则 ' + ((r.rulesEvaluated || []).length) + '/' + ((r.rules || []).length) + ' · 复用的 CPL 规则 ' + ((r.reusedCplRules || []).length) + '</div>';
  if(r.cplSnapshotValidation && r.cplSnapshotValidation.status){
    html += '<div class="row" style="gap:8px;flex-wrap:wrap;margin-top:6px" id="consCplSnapshotRow"><b style="font-weight:600">PCB↔CPL 坐标：</b>' + snapshotStateHtml(r.cplSnapshotValidation) + '</div>';
  }
  const cl = r.checklist || [];
  if(cl.length){
    html += '<div style="margin-top:8px"><b>检查总清单</b><table><thead><tr><th>分组</th><th>状态</th><th>说明</th></tr></thead><tbody>';
    cl.forEach(g => {
      html += '<tr><td>' + esc(g.label || g.group || '') + '</td><td>' + esc(g.status || '') + '</td><td>' + esc(g.message || g.detail || g.summary || '') + '</td></tr>';
    });
    html += '</tbody></table></div>';
  }
  const mx = r.matrix || [];
  if(mx.length){
    html += '<div style="margin-top:8px"><b>一致性矩阵</b> <span class="muted">✓ 一致 · ✗ 不一致/缺失 · ? 无法核对 · — 不适用</span><table><thead><tr><th>位号</th><th>角色/装配</th><th>原理图</th><th>PCB</th><th>BOM</th><th>CPL</th><th>采购</th><th>结果</th></tr></thead><tbody>';
    mx.slice(0, 200).forEach(row => {
      const cells = row.cells || {};
      html += '<tr><td>' + esc(row.designator || '') + '</td><td>' + esc([row.role, row.assembly].filter(Boolean).join(' / ')) + '</td>';
      ['schematic','pcb','bom','cpl','procurement'].forEach(k => {
        const v = cells[k] == null ? '—' : cells[k];
        html += '<td class="' + consCellClass(v) + '">' + esc(v) + '</td>';
      });
      html += '<td>' + esc(row.result || '') + '</td></tr>';
    });
    html += '</tbody></table>' + (mx.length > 200 ? '<div class="muted">仅显示前 200 行，共 ' + mx.length + ' 行，完整矩阵请下载 JSON。</div>' : '') + '</div>';
  }
  const issues = r.issues || [];
  html += '<div style="margin-top:8px"><b>跨源问题（' + issues.length + '）</b>';
  if(!issues.length){ html += '<div class="muted">没有跨源问题。</div>'; }
  else{
    html += '<table><thead><tr><th>级别</th><th>规则</th><th>位号</th><th>说明</th></tr></thead><tbody>';
    issues.slice(0, 120).forEach(it => {
      const sev = it.level || it.severity || '';
      const rule = it.rule || it.ruleId || '';
      const refs = Array.isArray(it.designators) ? it.designators.join(', ') : (it.designator || it.designators || '');
      const msg = it.message || it.detail || '';
      html += '<tr><td>' + esc(sev) + '</td><td>' + esc(rule) + '</td><td>' + esc(refs) + '</td><td>' + esc(msg) + '</td></tr>';
    });
    html += '</tbody></table>' + (issues.length > 120 ? '<div class="muted">仅显示前 120 条，完整问题与证据请下载 JSON / Markdown。</div>' : '');
  }
  html += '</div>';
  if(c.disclaimer) html += '<div class="muted" style="margin-top:6px">' + esc(c.disclaimer) + '</div>';
  out.className = 'cout'; out.innerHTML = html;
  if($('consDlJson')) $('consDlJson').onclick = () => downloadTextFile('easybom-consistency.json', JSON.stringify(r, null, 2), 'application/json;charset=utf-8');
  if($('consDlMd')) $('consDlMd').onclick = () => downloadTextFile('easybom-consistency.md', r.markdown || r.reportMarkdown || ('# EasyBOM 多源一致性报告' + String.fromCharCode(10, 10) + (c.summary || '') + String.fromCharCode(10, 10) + JSON.stringify(r, null, 2)), 'text/markdown;charset=utf-8');
}
async function runConsistencyCheck(){
  if(S.consBusy) return;
  S.consBusy = true;
  const btn = $('runConsistency'); if(btn){ btn.disabled = true; btn.textContent = '检查中…'; }
  try{
    const req = {profile: ($('consProfile') && $('consProfile').value) || 'strict',
                 useLatestVerify: !!($('consUseVerify') && $('consUseVerify').checked)};
    const snapInput = $('consSnapshot');
    if(snapInput && snapInput.files && snapInput.files[0]){
      const txt = await fileToText(snapInput.files[0]);
      try{ req.snapshot = JSON.parse(txt); }
      catch(e){ throw new Error('工程快照 JSON 解析失败：' + (e && e.message ? e.message : e)); }
    }else if(edaRoot()){
      try{ req.snapshot = await collectProjectSnapshot(); }catch(e){ /* 读取失败时交给服务端使用已有快照或标记缺失 */ }
    }
    const pcbInput = $('consPcb');
    if(pcbInput && pcbInput.files && pcbInput.files[0]){
      req.pcbFileBase64 = await fileToB64(pcbInput.files[0]); req.pcbName = pcbInput.files[0].name;
    }
    // P0-03：CPL 统一由服务端 activeCpl 提供，不再从 consCpl 输入框单独发送第二份文件
    const catInput = $('consCatalog');
    if(catInput && catInput.files && catInput.files[0]){
      req.catalogFileBase64 = await fileToB64(catInput.files[0]); req.catalogName = catInput.files[0].name;
    }
    const resp = await fetch('/api/consistency', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(req)});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error) throw new Error(d.error || ('HTTP ' + resp.status));
    S.consistency = d; renderConsistency();
    toast('多源一致性：' + ((d.conclusion && d.conclusion.summary) || d.conclusion && d.conclusion.status || '完成'), 4500);
  }catch(e){
    toast('一致性检查失败：' + (e && e.message ? e.message : e), 4500);
  }finally{
    S.consBusy = false;
    if(btn){ btn.disabled = false; btn.textContent = '开始多源一致性检查'; }
  }
}

async function readFromEda(silent){
  const root = edaRoot();
  if(!root){ if(!silent) toast('拿不到 EDA 接口，请手动导出 BOM 拖进来'); return false; }
  let projectContext = null;
  try{
    const info = await root.dmt_Project.getCurrentProjectInfo();
    if(info){
      const boards = (info.data || []).map(b => ({
        name: b.name || '',
        pages: ((b.schematic && b.schematic.page) || []).map(p => p.name || ''),
        pcb: (b.pcb && b.pcb.name) || ''
      }));
      projectContext = {
        source: 'eda',
        projectName: info.name || info.projectName || '',
        boardCount: boards.length,
        boards: boards
      };
    }
  }catch(e){ /* 上下文读取失败不影响导出 BOM */ }
  const cands = [];
  try { if(root.sch_ManufactureData) cands.push(root.sch_ManufactureData); } catch(e){}
  try { if(root.pcb_ManufactureData) cands.push(root.pcb_ManufactureData); } catch(e){}
  for(const api of cands){
    try{
      const file = await api.getBomFile('BOM', 'csv');
      if(!file) continue;
      const text = decodeBomBuffer(await file.arrayBuffer());
      if(!text || !text.trim()) continue;
      let name = '当前工程.csv';
      try{
        const doc = root.dmt_Project && root.dmt_Project.getCurrentDocumentName && root.dmt_Project.getCurrentDocumentName();
        if(doc) name = doc + '.csv';
      }catch(e){}
      const resp = await fetch('/api/audit', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({bomText:text, name:name, mode:S.mode, lcsc:S.lcsc, context:projectContext})
      });
      /* 不在读取 BOM 后自动调用 api.getComponentsOrderUrl()：
       * 该方法会向立创商城上传元件以生成配单链接，工程里只要有一个元件
       * 找不到，EDA 就会弹出原生模态「错误 元件不存在，上传失败！」，并
       * 卡住后面的 handle(resp)，导致审计结果不显示。配单页按钮本身已有
       * 通用立创商城回退地址，所以这里直接跳过自动取链接。 */
      await handle(resp);
      return true;
    }catch(e){ /* 这个 API 拿不到就试下一个 */ }
  }
  if(!silent) toast('没取到 BOM：请确认工程里有器件，或手动拖入 CSV');
  return false;
}
if(IN_FRAME) $('readEda').style.display = '';
$('readEda').onclick = () => readFromEda(false);

/* ---------- 一键修复写回 EDA ----------
 * 只写确定性自动修复项里能落到原理图器件的字段（当前是「分类」）。
 * 通过 EDA 扩展 API sch_PrimitiveComponent.modify 修改器件的自定义属性，
 * 不改位号/封装/选型，避免误改原理图连接；数量是整板汇总值，需在导出表中确认。 */
async function writeBackToEda(){
  const root = edaRoot();
  const compApi = root && root.sch_PrimitiveComponent;
  if(!compApi || typeof compApi.modify !== 'function'){
    toast('当前 EDA 版本不支持写回器件属性，请导出修订 BOM');
    return;
  }
  const actions = (((S.data && S.data.fix && S.data.fix.actions) || [])
    .filter(a => a.kind === 'auto' && a.field === 'category' && a.to));
  if(!actions.length){
    toast('当前没有可写回的分类自动修复项；数量等请在修订 BOM 中确认');
    return;
  }
  let comps = [];
  try{ comps = await compApi.getAll(); }catch(e){}
  const byDes = {};
  for(const c of (comps || [])){
    try{
      const d = c.getState_Designator ? String(c.getState_Designator() || '') : '';
      if(d) (byDes[d] = byDes[d] || []).push(c);
    }catch(e){}
  }
  let ok = 0; const missing = [];
  for(const a of actions){
    const refs = String(a.designator || '').split(',').map(x => x.trim()).filter(Boolean);
    for(const d of refs){
      for(const c of (byDes[d] || [])){
        try{
          await compApi.modify(c.getState_PrimitiveId(), {otherProperty: {'分类': String(a.to)}});
          ok++;
        }catch(e){}
      }
    }
    if(!refs.some(d => (byDes[d] || []).length)) missing.push(a.designator);
  }
  if(ok){
    toast('已写回 EDA：' + ok + ' 个器件补上分类'
      + (missing.length ? '；未找到位号 ' + missing.join('、') : '') + '。建议重新读取 BOM 复核');
  }else{
    toast('没有找到可写回的器件' + (missing.length ? '：' + missing.join('、') : '，请先打开原理图页再试'));
  }
}
if(IN_FRAME){
  $('writeEda').style.display = '';
  $('writeEda').onclick = writeBackToEda;
}

/* ---------- 三档模式切换 ---------- */
function switchTab(name){
  S.tab = name;
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('on', t.dataset.tab === name));
  render();
}
document.querySelectorAll('.mode').forEach(btn => btn.onclick = async () => {
  const mode = btn.dataset.mode;
  const sameMode = S.mode === mode;
  setModeVisual(mode);
  if(!S.data){
    toast(mode === 'paste'
      ? '已切到「AI 一键分析」：导入 BOM 或从 EDA 读取后会自动分析'
      : '已切到「' + MODE_LABEL[mode] + '」，导入 BOM 后生效');
    return;
  }
  if(mode === 'paste'){
    const already = S.data.ai && S.data.ai.mode === 'paste';
    if(!already){
      try{
        const resp = await fetch('/api/mode', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({mode})
        });
        const data = await resp.json();
        if(resp.ok && !data.error) apply(data);
      }catch(e){ /* 下面 runWebAi 会再次请求并给出明确错误 */ }
    }
    if(S.data.ai && (S.data.ai.rows || []).length){
      switchTab('ai');
      toast('已显示 AI 审计表；要重新核对可再点「重新 AI 分析」');
      return;
    }
    await runWebAi();
    return;
  }
  if(sameMode && S.data.ai && S.data.ai.mode === mode){ return; }
  toast('正在按「' + MODE_LABEL[mode] + '」重算…');
  try{
    const resp = await fetch('/api/mode', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({mode})
    });
    const data = await resp.json();
    if(!resp.ok || data.error){ toast('切换失败：' + (data.error || resp.status)); return; }
    apply(data);
  }catch(e){ toast('切换失败：服务未响应'); }
});

/* ---------- 供应链校验开关：默认关闭，勾上才联网 ---------- */
$('lcscToggle').onchange = async (e) => {
  const on = e.target.checked;
  S.lcsc = on;
  $('supplybar').classList.toggle('on', on);
  if(!S.data){
    toast(on ? '已开启：下次审计会联网核对立创商城（免账号免 Key）' : '已关闭供应链校验');
    return;
  }
  toast(on ? '正在立创商城核对库存/价格/替代料（已缓存直接命中）…' : '正在关闭供应链校验并重算…', 6000);
  try{
    const resp = await fetch('/api/supply', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({enabled:on})
    });
    const data = await resp.json();
    if(!resp.ok || data.error){
      toast('切换失败：' + (data.error || resp.status));
      e.target.checked = !on; S.lcsc = !on;
      $('supplybar').classList.toggle('on', !on);
      return;
    }
    apply(data);
    const sp = data.supply || {};
    if(on) toast(sp.status || '已开启并完成立创商城核对', 6000);
    else toast('已关闭供应链校验（恢复纯离线规则）');
  }catch(err){
    toast('切换失败：服务未响应');
    e.target.checked = !on; S.lcsc = !on;
    $('supplybar').classList.toggle('on', !on);
  }
};

/* ---------- ② AI 一键分析（有 Key 直连 API，无 Key 自动走 DeepSeek 网页版） ---------- */
async function runWebAi(){
  if(!S.data){ toast('先导入 BOM 或从 EDA 读取工程'); return; }
  if(S.webBusy) return;
  S.webBusy = true;
  const btn = $('runWebAi');
  const engine = (S.data && S.data.ai && S.data.ai.autoEngine) || 'web';
  if(btn){ btn.disabled = true; btn.textContent = 'AI 分析中…'; }
  $('webAiCard').style.display = 'block';
  $('packCost').textContent = '分析中…';
  $('webAiState').textContent = engine === 'api'
    ? '正在调用本机配置的 DeepSeek API 生成审计表，通常 5-20 秒，不用复制任何内容…'
    : '正在打开 DeepSeek 网页版并发送审计提示词…如果是第一次使用，请在弹出的浏览器窗口完成登录（只需一次），登录后会自动继续，请不要关闭窗口。';
  toast(engine === 'api' ? '正在一键调用 DeepSeek 生成审计表…' : '已开始 AI 分析：首次使用请在弹出的 DeepSeek 窗口登录一次', 6000);
  try{
    const resp = await fetch('/api/ai/web', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:'{}'
    });
    let data = {};
    try{ data = await resp.json(); }catch(e){}
    if(!resp.ok || data.error){
      const msg = data.error || ('服务返回 ' + resp.status);
      $('packCost').textContent = '未完成';
      $('webAiState').textContent = 'AI 分析未完成：' + msg;
      toast('AI 分析未完成：' + msg, 9000);
      return;
    }
    S.webBusy = false;
    apply(data);
    switchTab('ai');
    const n = ((data.ai && data.ai.rows) || []).length;
    toast('AI 审计表已生成（' + n + ' 行）', 5000);
  }catch(e){
    $('packCost').textContent = '未完成';
    $('webAiState').textContent = 'AI 分析失败：本地服务未响应，请确认 EasyBOM 服务仍在运行';
    toast('AI 分析失败：本地服务未响应');
  }finally{
    S.webBusy = false;
    if(btn){
      btn.disabled = false;
      const n = ((S.data && S.data.ai && S.data.ai.rows) || []).length;
      btn.textContent = n ? '重新 AI 分析' : '一键 AI 分析';
    }
  }
}
$('runWebAi').onclick = () => runWebAi();

/* ---------- 报告导出（HTML / Word） ---------- */
/* 报告走服务端生成：页面里没有完整模板，而且 docx 得靠 python-docx 写盘。
   导出时 skip_ai：报告只落已经算出来的结论，不会为了导出再付一次模型钱。 */
async function exportReport(fmt, btn){
  if(!S.data){ toast('先做一次审计'); return; }
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = '生成中…';
  try{
    const r = await fetch('/api/report', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({format: fmt})});
    const d = await r.json();
    if(!r.ok || d.error){ toast('导出失败：' + (d.error || r.status)); return; }
    toast('报告已生成：' + d.path, 8000);
  }catch(e){ toast('导出失败：服务未响应'); }
  finally{ btn.disabled = false; btn.textContent = old; }
}
$('expReport').onclick = (e) => exportReport('html', e.currentTarget);
$('expDocx').onclick = (e) => exportReport('docx', e.currentTarget);
$('expFeedback').onclick = async () => {
  if(!S.data){ toast('先做一次审计'); return; }
  try{
    const resp = await fetch('/api/feedback');
    if(!resp.ok){ toast('还没有可导出的反馈记录'); return; }
    const obj = await resp.json();
    const stem = (S.data.source || 'bom').replace(/\\.[^.]+$/, '');
    download(stem + '_问题反馈.json', JSON.stringify(obj, null, 2));
    toast('已导出问题反馈（' + (obj.total || 0) + ' 条）');
  }catch(e){ toast('导出失败：' + e); }
};

/* ---------- ③ 模式：Key 配置 ---------- */
/* 只回「有没有 Key」和掩码，页面永远拿不到明文——配置面板贴在共享屏幕上也不怕 */
async function loadConfig(){
  try{
    const r = await fetch('/api/config');
    const d = await r.json();
    if(!r.ok) return;
    const a = d.ai || {};
    $('cfgProvider').value = a.provider || '';
    $('cfgModel').value = a.model || '';
    $('cfgBase').value = a.base_url || '';
    $('cfgKeyHint').textContent = a.has_key ? '已保存 ' + (a.masked || '') + '（' + (a.source || '') + '）'
                                            : '还没保存 Key';
    if(d.configPath) $('keyWhere').textContent = '存在本机 ' + d.configPath + '，不进仓库';
    $('keyState').textContent = a.has_key
      ? '③ 模式已配置：' + (a.provider || '—') + ' / ' + (a.model || '—') + (a.masked ? ' · Key ' + a.masked : '')
      : '③ 模式未配置 Key：点「设置 Key」填自己的，或改用 ①② 两种不花钱的方式';
  }catch(e){}
}
$('openKey').onclick = () => {
  const p = $('keyPanel');
  p.style.display = p.style.display === 'none' ? 'block' : 'none';
  if(p.style.display === 'block') loadConfig();
};
$('saveKey').onclick = () => saveKey(false);
$('testKey').onclick = () => saveKey(true);
async function saveKey(rerun){
  const body = {ai: {
    provider: $('cfgProvider').value.trim(),
    model: $('cfgModel').value.trim(),
    base_url: $('cfgBase').value.trim(),
    api_key: $('cfgKey').value.trim()      // 空＝不改已存的 Key
  }};
  try{
    const r = await fetch('/api/config', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(body)});
    const d = await r.json();
    if(!r.ok || d.error){ toast('保存失败：' + (d.error || r.status)); return; }
    $('cfgKey').value = '';
    const a = d.ai || {};
    $('cfgKeyHint').textContent = a.has_key ? '已保存 ' + (a.masked || '') : '还没保存 Key';
    $('keyState').textContent = a.has_key
      ? '③ 模式已配置：' + (a.provider || '—') + ' / ' + (a.model || '—') + (a.masked ? ' · Key ' + a.masked : '')
      : '③ 模式未配置 Key';
    toast(rerun ? '已保存，正在用 ③ 模式重跑当前工程…' : '已保存到本机配置');
    if(!rerun) return;
    setModeVisual('api');
    if(!S.data){ toast('还没有审计结果，先导入 BOM'); return; }
    const resp = await fetch('/api/mode', {method:'POST', headers:{'Content-Type':'application/json'},
                                            body: JSON.stringify({mode:'api'})});
    const data = await resp.json();
    if(!resp.ok || data.error){ toast('试跑失败：' + (data.error || resp.status)); return; }
    apply(data);
  }catch(e){ toast('保存失败：服务未响应'); }
}

/* ---------- 规则开关 ---------- */
/* 关掉的规则不进审计，也不会在报告里出现：审计标准是「你认可的规则集」，不是软件内置的那一版 */
$('openRules').onclick = async () => {
  const p = $('rulesPanel');
  if(p.style.display === 'block'){ p.style.display = 'none'; return; }
  p.style.display = 'block';
  try{
    const r = await fetch('/api/rules');
    const d = await r.json();
    if(!r.ok){ toast('读取规则失败：' + (d.error || r.status)); return; }
    renderRules(d.rules || []);
  }catch(e){ toast('读取规则失败：服务未响应'); }
};
$('closeRules').onclick = () => { $('rulesPanel').style.display = 'none'; };
function renderRules(rows){
  let html = '';
  for(const r of rows){
    html += '<label class="rule"><input type="checkbox" data-rule="' + esc(r.id) + '"' +
            (r.disabled ? '' : ' checked') + '>' +
            '<span class="badge ' + r.level + '">' + r.level + '</span>' +
            '<code>' + esc(r.id) + '</code> <span>' + esc(r.title) + '</span></label>';
  }
  $('rulesList').innerHTML = html;
}
$('saveRules').onclick = async () => {
  const disabled = [];
  $('rulesList').querySelectorAll('input[data-rule]').forEach(cb => { if(!cb.checked) disabled.push(cb.dataset.rule); });
  try{
    const r = await fetch('/api/rules', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({disabled: disabled})});
    const d = await r.json();
    if(!r.ok || d.error){ toast('保存失败：' + (d.error || r.status)); return; }
    if(d.audit) apply(d.audit);
    toast(disabled.length ? '已停用 ' + disabled.length + ' 条规则并重算' : '已恢复全部规则并重算');
  }catch(e){ toast('保存失败：服务未响应'); }
};

/* ---------- 改版对比 ---------- */
/* 不用再拖一个旧文件：同一工程名前后各审一次，这里自动拿最近两次做对比 */
async function renderDiff(){
  $('view').innerHTML = '<div class="empty">正在对比最近两次审计…</div>';
  try{
    const r = await fetch('/api/diff');
    const d = await r.json();
    if(!r.ok || d.error){ $('view').innerHTML = '<div class="empty">' + esc(d.error || '还没有可对比的记录') + '</div>'; return; }
    const rc = d.riskCounts || {};
    const counts = ['高风险','中风险','提示'].map(k => '<b>' + k + '</b> ' + (rc[k] || 0)).join(' · ');
    let html = '<div class="ai"><h3>基线 ' + esc(d.before.name) + '（' + esc(d.before.at) + '，' + d.before.rows + ' 行）' +
      ' → 当前 ' + esc(d.after.name) + '（' + esc(d.after.at) + '，' + d.after.rows + ' 行）</h3>' +
      '<div class="foot">变化：新增 ' + d.added.length + ' 行 · 删除 ' + d.removed.length + ' 行 · 改料号/参数 ' + d.changed.length + ' 行 · 风险 ' + counts + '</div>';
    if(!d.risks.length && !d.added.length && !d.removed.length && !d.changed.length){
      html += '<p class="muted">两次 BOM 完全一致，没有改版差异。</p></div>';
      $('view').innerHTML = html; return;
    }
    if(d.risks.length){
      html += '<h3>要先人眼确认的风险</h3><table><thead><tr><th style="width:90px">级别</th><th style="width:130px">位号</th><th>原因</th></tr></thead><tbody>';
      for(const k of d.risks){
        html += '<tr><td>' + esc(k.level) + '</td><td class="mono">' + esc((k.designators || []).join(', ')) + '</td>' +
                '<td>' + esc(k.reason) + (k.changes && k.changes.length ? '<div class="foot">' + esc(k.changes.join('；')) + '</div>' : '') + '</td></tr>';
      }
      html += '</tbody></table>';
    }
    if(d.changed.length){
      html += '<h3>改动的物料</h3><table><thead><tr><th style="width:130px">位号</th><th>变化</th></tr></thead><tbody>';
      for(const c of d.changed){
        html += '<tr><td class="mono">' + esc((c.designators || []).join(', ')) + '</td>' +
                '<td>' + esc((c.changes || []).join('；')) + '</td></tr>';
      }
      html += '</tbody></table>';
    }
    for(const [label, rows] of [['新增物料', d.added], ['删除物料', d.removed]]){
      if(!rows.length) continue;
      html += '<h3>' + label + '（' + rows.length + ' 行）</h3><table><thead><tr><th style="width:150px">位号</th><th>型号</th><th style="width:150px">封装</th><th style="width:70px">用量</th></tr></thead><tbody>';
      for(const it of rows){
        const refs = Array.isArray(it.designators) ? it.designators.join(', ') : (it.designators || '');
        html += '<tr><td class="mono">' + esc(refs) + '</td>' +
                '<td>' + esc(it.mpn || it.value || '') + '</td><td class="muted">' + esc(it.footprint || '') + '</td>' +
                '<td>' + (it.quantity != null ? it.quantity : '') + '</td></tr>';
      }
      html += '</tbody></table>';
    }
    html += '</div>';
    $('view').innerHTML = html;
  }catch(e){ $('view').innerHTML = '<div class="empty">对比失败：服务未响应</div>'; }
}

/* ---------- 修复建议、问一问与规则包 ---------- */
function renderFix(){
  const f = (S.data && S.data.fix) || null;
  const box = $('fixList');
  if(!box) return;
  if(!f){
    $('fixStats').textContent = '';
    box.innerHTML = '<span class="muted">暂无修复建议</span>';
    return;
  }
  $('fixStats').textContent = f.summary || '';
  const actions = f.actions || [];
  if(!actions.length){
    box.innerHTML = '<span class="muted">当前没有需要修复的问题，可以直接去下单清单。</span>';
    return;
  }
  const autoActions = actions.filter(a => a.kind === 'auto' && a.changeId);
  const selectedAuto = autoActions.filter(a => S.fixSelected.has(a.changeId)).length;
  $('fixStats').textContent = (f.summary || '') + (autoActions.length ? ' · 已选 ' + selectedAuto + '/' + autoActions.length + ' 项自动修复' : '');
  let html = '';
  for(const a of actions.slice(0, 20)){
    const kind = a.kind === 'auto' ? '<span class="fixkind auto">自动</span>' : '<span class="fixkind manual">待人工</span>';
    let chk = '';
    if(a.kind === 'auto' && a.changeId){
      chk = '<input type="checkbox" class="fixChk" data-cid="' + esc(a.changeId) + '"' +
            (S.fixSelected.has(a.changeId) ? ' checked' : '') + ' style="margin:0 4px 0 0;vertical-align:-1px">';
    }
    let line = (a.changeId ? '<span class="muted mono">' + esc(a.changeId) + '</span> ' : '') +
      '<b>' + esc(a.designator || '—') + '</b> · ' + esc(a.ruleTitle || a.rule || '');
    if(a.kind === 'auto' && a.field) line += ' · ' + esc(a.from) + ' → ' + esc(a.to);
    else if(a.message) line += '：' + esc(a.message);
    html += '<div class="fixrow">' + chk + kind + '<span>' + line + '</span></div>';
  }
  if(actions.length > 20) html += '<div class="muted">……还有 ' + (actions.length - 20) + ' 项，可导出修订 BOM 或看问题清单</div>';
  const btn = $('expFixed');
  if(btn && autoActions.length) btn.textContent = '导出修订 BOM（已选 ' + selectedAuto + '/' + autoActions.length + ' 项）';
  box.innerHTML = html;
  box.querySelectorAll('.fixChk').forEach(chk => chk.onchange = () => {
    const cid = chk.dataset.cid;
    if(chk.checked) S.fixSelected.add(cid); else S.fixSelected.delete(cid);
    renderFix();
  });
}
$('askBtn').onclick = async () => {
  const q = ($('askInput').value || '').trim();
  if(!q){ toast('先输入一个问题'); return; }
  $('askOut').textContent = '正在根据当前审计结果回答…';
  try{
    const resp = await fetch('/api/ask', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({question:q, useAi: $('askAi').checked})});
    const r = await resp.json();
    if(!resp.ok || r.error){ $('askOut').textContent = '回答失败：' + (r.error || resp.status); return; }
    $('askOut').textContent = (r.answer || '') + (r.note ? '\\n（' + r.note + '）' : '');
  }catch(e){ $('askOut').textContent = '回答失败：' + e; }
};
$('askInput').onkeydown = (e) => { if(e.key === 'Enter') $('askBtn').click(); };
$('expFixed').onclick = async () => {
  if(!S.data){ toast('先做一次审计'); return; }
  try{
    const autoIds = ((S.data.fix && S.data.fix.actions) || [])
        .filter(a => a.kind === 'auto' && a.changeId).map(a => a.changeId);
    let changeIds = null;
    if(autoIds.length){
      changeIds = autoIds.filter(id => S.fixSelected.has(id));
      if(!changeIds.length){ toast('请至少勾选一项要应用的自动修复'); return; }
    }
    const resp = await fetch('/api/fix/apply', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(changeIds ? {changeIds} : {})});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('导出失败：' + (d.error || resp.status)); return; }
    const stem = (S.data.source || 'bom').replace(/\\.[^.]+$/, '');
    download(stem + '_修订.csv', d.csv || '');
    toast('已导出修订 BOM（应用自动修复 ' + (d.applied || 0) + ' 项；上传修订文件可按记录安全撤销）');
  }catch(e){ toast('导出失败：' + e); }
};
$('expFixRecord').onclick = async () => {
  if(!S.data){ toast('先做一次审计'); return; }
  try{
    const resp = await fetch('/api/export/fix-record.json');
    if(!resp.ok){ toast('还没有可导出的修改记录'); return; }
    const obj = await resp.json();
    const stem = (S.data.source || 'bom').replace(/\\.[^.]+$/, '');
    download(stem + '_修改记录.json', JSON.stringify(obj, null, 2));
    toast('已导出修改记录（自动修复 ' + (obj.autoFixed || 0) + ' 项）');
  }catch(e){ toast('导出失败：' + e); }
};
$('pickUndo').onclick = () => { if(!S.data){ toast('先做一次审计并生成修订 BOM'); return; } $('undoFile').click(); };
$('undoFile').onchange = async (e) => {
  const file = (e.target.files || [])[0];
  e.target.value = '';
  if(!file) return;
  try{
    const text = await file.text();
    const pResp = await fetch('/api/fix/undo-preview', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({bomText:text})});
    const preview = await pResp.json().catch(() => ({}));
    if(!pResp.ok || preview.error){ toast('撤销预览失败：' + (preview.error || pResp.status)); return; }
    if(!preview.restored && !preview.conflictCount){
      toast('没有需要恢复的项（' + (preview.summary || '') + '）'); return;
    }
    if(preview.conflictCount > 0){
      const ok = confirm(preview.summary + '。人工修改冲突项会保留当前值，是否继续导出恢复 BOM？');
      if(!ok) return;
    }
    const resp = await fetch('/api/fix/undo', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({bomText:text})});
    const d = await resp.json().catch(() => ({}));
    if(!resp.ok || d.error){ toast('撤销失败：' + (d.error || resp.status)); return; }
    const stem = (file.name || 'bom').replace(/\\.[^.]+$/, '');
    download(stem + '_恢复.csv', d.csv || '');
    toast(d.summary || ('已恢复 ' + (d.restored || 0) + ' 项'));
  }catch(err){ toast('撤销失败：' + err); }
};
$('rulePack').onchange = async (e) => {
  const name = e.target.value || '';
  if(!S.data){
    S.rulePack = name;
    toast(name ? '已选择工程严格包：下次审计会追加规则包检查' : '已切回默认规则');
    return;
  }
  toast(name ? '正在按工程严格包重算（不改动默认规则结论）…' : '正在切回默认规则…');
  try{
    const resp = await fetch('/api/rule-pack', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({name})});
    const data = await resp.json();
    if(!resp.ok || data.error){ toast('切换规则包失败：' + (data.error || resp.status)); e.target.value = S.rulePack; return; }
    S.rulePack = name;
    apply(data);
    toast(name ? '已启用规则包：' + ((data.rulePack && data.rulePack.label) || name) : '已切回默认规则');
  }catch(err){ toast('切换规则包失败：' + err); e.target.value = S.rulePack; }
};
/* 自定义规则包：导入一份 JSON，立即按原 BOM 重算；包名会自动加入下拉框 */
$('importPack').onclick = () => $('packFile').click();
$('packFile').onchange = async (e) => {
  const file = e.target.files && e.target.files[0];
  if(!file) return;
  if(!S.data){
    toast('请先导入或从 EDA 读取一份 BOM，再导入规则包');
    e.target.value = '';
    return;
  }
  let pack;
  try{
    pack = JSON.parse(await file.text());
  }catch(err){
    toast('规则包 JSON 解析失败：' + err);
    e.target.value = '';
    return;
  }
  toast('正在按导入的规则包重算（不改动默认规则结论）…');
  try{
    const resp = await fetch('/api/rule-pack', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({pack})});
    const data = await resp.json();
    if(!resp.ok || data.error){
      toast('规则包导入失败：' + (data.error || resp.status));
      e.target.value = '';
      return;
    }
    apply(data);
    toast('已启用规则包：' + ((data.rulePack && data.rulePack.label) || file.name));
  }catch(err){ toast('规则包导入失败：' + err); }
  e.target.value = '';
};

/* ---------- 打样下单清单 ---------- */
function fmtQty(v){
  const n = Number(v || 0);
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 1000) / 1000);
}
function renderOrder(){
  const box = $('orderbar');
  if(!box) return;
  const o = (S.data && S.data.order) || null;
  if(!o){
    $('orderStats').textContent = '这次结果没有下单清单（请重新审计一次）';
    $('orderTable').innerHTML = '';
    return;
  }
  const boards = S.boards || 1;
  const rows = o.rows || [];
  const hasQuote = Number(o.quotedParts || 0) > 0;
  let total = 0;
  let estTotal = 0;
  let estCount = 0;
  let html = '<thead><tr><th>位号</th><th>型号 / 值</th><th>封装</th><th>立创编号</th><th>单套用量</th><th>本单需求</th>';
  if(hasQuote) html += '<th>参考单价</th><th>起订量</th><th>预计采购量</th><th>参考小计</th>';
  html += '</tr></thead><tbody>';
  for(const r of rows){
    const need = Number(r.unitQty || 0) * boards;
    total += need;
    html += '<tr><td class="mono">' + esc(r.designators || '') + '</td>' +
            '<td>' + esc(r.comment || r.value || '') + '</td>' +
            '<td class="muted">' + esc(r.footprint || '') + '</td>' +
            '<td class="mono">' + esc(r.supplier_pn || '') + '</td>' +
            '<td>' + fmtQty(r.unitQty) + '</td>' +
            '<td><b>' + fmtQty(need) + '</b></td>';
    if(hasQuote){
      if(r.price !== null && r.price !== undefined && isFinite(Number(r.price))){
        const moq = Number(r.moq || 0);
        const buy = Math.max(need, moq);
        const sub = Number(r.price) * buy;
        estTotal += sub;
        estCount += 1;
        html += '<td>¥' + Number(r.price).toFixed(4).replace(/0+$/, '').replace(/\\.$/, '') + '</td>' +
                '<td class="muted">' + (moq > 0 ? fmtQty(moq) : '—') + '</td>' +
                '<td>' + fmtQty(buy) + '</td>' +
                '<td>¥' + sub.toFixed(2) + '</td>';
      }else{
        html += '<td class="muted">—</td><td class="muted">—</td><td class="muted">—</td><td class="muted">以立创为准</td>';
      }
    }
    html += '</tr>';
  }
  if(!rows.length){
    html += '<tr><td colspan="' + (hasQuote ? 10 : 6) + '" class="muted">没有需要下单的物料（可能全是不贴/空 BOM）</td></tr>';
  }
  html += '</tbody>';
  $('orderTable').innerHTML = html;
  const dnp = o.skippedDnp ? (' · 已剔除不贴(DNP/NC) ' + o.skippedDnp + ' 行') : '';
  const zero = o.skippedZero ? (' · 已剔除零数量 ' + o.skippedZero + ' 行（请看审计 Warning）') : '';
  let stats = '本工程：' + (o.uniqueParts || 0) + ' 种物料 · 单套 ' +
    fmtQty(o.placementsPerBoard) + ' 个用量 · 当前 ' + boards + ' 套共需 ' + fmtQty(total) + ' 个' + dnp + zero;
  if(hasQuote && estCount){
    stats += ' · 参考合计 ¥' + estTotal.toFixed(2) + '（已报价 ' + estCount + '/' + (o.uniqueParts || 0) + ' 种）';
  }
  if(o.riskParts) stats += ' · 风险提示 ' + o.riskParts + ' 种（见预计采购量下方）';
  $('orderStats').textContent = stats;
  const sel = $('boardQty');
  if(sel) sel.value = String(boards);
  const btn = $('goOrder');
  if(btn) btn.textContent = S.orderUrl ? '去立创商城看价下单' : '打开立创商城 BOM 配单页';
  const exp = $('expBom');
  if(exp) exp.textContent = '导出 ' + boards + ' 套下单 BOM';
  let hint = '数量按「单套用量 × ' + boards + ' 套」算；商城购买数量常按最小包装/起订量取整（例如 2 个电阻要买 100 个），并非按 100 块板算，价格与交期以立创页面为准。';
  if(hasQuote){
    hint += ' 表中的参考单价来自立创商城公开查询的最低档单价，预计采购量已按起订量取整，仅供下单前预估。';
  }else{
    hint += ' 勾选上方「联网核对立创商城」后，这里会显示已核对料号的参考单价和预计合计。';
  }
  if(boards > 1 && S.orderUrl){
    hint += ' 当前已选 ' + boards + ' 套：可在立创页面把「采购套数」改成 ' + boards + ' 套，或上传刚导出的 BOM。';
  }
  $('orderHint').textContent = hint;
}
$('boardQty').onchange = (e) => {
  S.boards = Math.max(1, parseInt(e.target.value, 10) || 1);
  renderOrder();
  toast('已按 ' + S.boards + ' 套计算下单需求（单套用量不变）');
};
$('goOrder').onclick = () => {
  if(S.orderUrl){
    if(!openUrl(S.orderUrl)) toast('没能自动打开，请手动访问：' + S.orderUrl, 8000);
    else if((S.boards || 1) > 1) toast('已打开立创配单页：记得把「采购套数」改为 ' + S.boards + ' 套', 6000);
    return;
  }
  // 没有 EDA 一键配单地址（如拖入 CSV 审计）时，打开立创 BOM 配单首页，上传导出的 BOM 即可
  if(openUrl('https://bom.szlcsc.com/')){
    toast('已打开立创 BOM 配单页：上传「导出 ' + (S.boards || 1) + ' 套下单 BOM」生成的价格即为本工程实时价', 7000);
  }else{
    toast('没能自动打开，请手动访问 https://bom.szlcsc.com/ 并上传导出的下单 BOM', 8000);
  }
};
$('expBom').onclick = async () => {
  if(!S.data){ toast('先做一次审计'); return; }
  try{
    const boards = S.boards || 1;
    const r = await fetch('/api/export/bom.csv?boards=' + boards);
    if(!r.ok){ toast('导出失败：' + r.status); return; }
    const src = String((S.data && S.data.source) || 'easybom').replace(/\\.[^.]+$/, '').replace(/[\\\\/:*?"<>|]/g, '_');
    download(src + '_' + boards + '套_下单BOM.csv', await r.text());
  }catch(e){ toast('导出失败，请确认本地服务在运行'); }
};
$('expAi').onclick = () => {
  const rows = (S.data && S.data.ai && S.data.ai.rows) || [];
  if(!rows.length){ toast('当前没有 AI 审计表可导出'); return; }
  const head = ['位号','类别','检查项','发现','证据','风险','建议动作','人工确认'];
  const body = rows.map(r => [r.designator,r.category,r.check,r.finding,r.evidence,r.risk,r.action,r.confirm]);
  download('easybom-ai-audit.csv',
    '\\ufeff' + [head, ...body].map(r => r.map(csvCell).join(',')).join('\\r\\n'));
};

/* P2-01：页头显示构建版本/提交/连接端口；区分扩展版本、服务版本、快照 schema，不暴露路径/用户名 */
async function loadBuildInfo(){
  const el = $('buildMeta'); if(!el || window.__EASY_DATA__) return;
  try{
    const r = await fetch('/api/health');
    if(!r.ok) throw new Error('HTTP ' + r.status);
    const h = await r.json();
    const host = location.host || ('127.0.0.1:' + (h.port || ''));
    // 正式展示只保留简洁版本与连接状态；构建提交/schema/端口/规则集收进“关于 / 技术信息”
    el.textContent = 'EasyBOM ' + (h.displayVersion || ('v' + (h.version || '?'))) + ' ● 本地服务已连接';
    const tech = $('buildTech');
    if(tech){
      tech.textContent = '服务构建 v' + (h.version || '?') + (h.buildType ? '-' + h.buildType : '')
        + ' · 提交 ' + (h.gitCommit || '未知')
        + ' · 快照 schema ' + (h.snapshotSchemaVersion || '?')
        + ' · 连接 ' + host
        + ' · 规则集 ' + ((h.ruleset && (h.ruleset.version || h.ruleset.rules_version)) || '__RULESET__');
    }
  }catch(e){
    const ver = (el.getAttribute('data-build-version') || '').replace(/^v/, '') || '?';
    el.textContent = 'EasyBOM v' + ver + ' ● 本地服务未连接（请启动 EasyBOM 服务）';
  }
}
loadBuildInfo();

/* 从扩展进来时：页面自己把「最近一次审计」和「下单页地址」取回来 */
(async () => {
  try{
    const r = await fetch('/api/order-url');
    if(r.ok){ const d = await r.json(); S.orderUrl = d.url || ''; }
  }catch(e){}
  if(window.__EASY_DATA__) return;
  if(IN_FRAME){
    // 扩展里点菜单进来：直接读当前工程，省掉「导出→拖进来」两步
    const ok = await readFromEda(true);
    if(ok) return;
  }
  try{
    const r = await fetch('/api/latest');
    if(r.ok) apply(await r.json());
  }catch(e){}
})();

/* 静态快照（easybom render 生成的文件）自带结果，打开即看，不必连服务 */
if(window.__EASY_DATA__) apply(window.__EASY_DATA__);

/* 页头那行「③ 模式配置状态」：连服务时才查，静态快照不查 */
if(!window.__EASY_DATA__ ) loadConfig();
</script>
</body>
</html>
"""