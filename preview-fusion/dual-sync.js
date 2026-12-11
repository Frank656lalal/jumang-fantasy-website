/* Independent data ages. A timetable is configuration, not proof of a successful run. */
(function (root) {
  'use strict';
  const esc = (v) =>
    String(v ?? '').replace(
      /[&<>"']/g,
      (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]
    );
  const schedule = [
    ['A', '周四 18:00', '—', '开新周'],
    ['B', '周五 11:55 / 12:55', '周五 14:30', '周四夜赛'],
    ['C', '周一 08:45 / 09:45', '周一 09:00', '周日下午场'],
    ['D', '周一 12:30 / 13:30', '周一 14:30', '周日夜赛'],
    ['E', '周二 12:30 / 13:30', '周二 14:30', '周一夜赛'],
    ['F', '周二 20:00', '周二 18:00', '全周收官'],
  ];
  function ages(data) {
    const curves = (data.matchups || [])
      .map((m) => root.JFFLFusion?.safeCurve(m.pbpCurve))
      .filter(Boolean);
    const dates = curves.map((c) => Date.parse(c.computedAt)).filter(Number.isFinite);
    return {
      count: curves.length,
      oldest: dates.length ? new Date(Math.min(...dates)).toISOString() : null,
      newest: dates.length ? new Date(Math.max(...dates)).toISOString() : null,
      checkpoints: [
        ...new Set(curves.map((c) => c.checkpoint).filter((x) => typeof x === 'string')),
      ],
    };
  }
  function render(data, stamp) {
    const target = document.getElementById('dual-sync');
    if (!target) return;
    const a = ages(data),
      when = a.newest ? esc(stamp(a.newest)) : '等待逐档数据';
    target.innerHTML = `<details class="dual-panel"><summary><span>双轨同步 <small>ESPN 6 节点 · PBP 5 节点</small></span><span class="dual-status">${a.count ? 'PBP ' + a.count + ' / ' + data.matchups.length + ' 组已载入' : 'PBP 待接入'} <span aria-hidden="true">＋</span></span></summary><div class="dual-body"><div class="dual-ages"><div><small>ESPN 基础快照</small><strong>${esc(stamp(data.syncedAt))}</strong><p>${esc(data.lastSync?.checkpoint || '历史快照')} · ${data.phase === 'closed' ? '上周收官' : '本周进行中'} · 北京时间</p></div><div><small>PBP 曲线生成时间</small><strong>${when}</strong><p>${a.count ? (a.checkpoints.length ? '检查点 ' + esc(a.checkpoints.join(' / ')) + ' · ' : '') + '北京时间' : '下一次成功生成后自动显示'}${a.oldest && a.oldest !== a.newest ? ' · 各对阵时间不同，详情内查看' : ''}</p></div></div><div class="dual-scroll" tabindex="0" aria-label="双轨检查点时间表，可横向滑动"><table><thead><tr><th>节点</th><th>ESPN（北京）</th><th>PBP（北京）</th><th>内容</th></tr></thead><tbody>${schedule.map((r) => '<tr>' + r.map((v, i) => `<${i ? 'td' : 'th'}>${esc(v)}</${i ? 'td' : 'th'}>`).join('') + '</tr>').join('')}</tbody></table></div><p class="dual-help">ESPN 两个时间分别对应美东夏令时 / 冬令时。PBP 时间全年固定；任务可能排队或等待上游发布。没有新数据时保留上次结果。边缘数据可有约 1 分钟延迟，重新打开页面后读取最新数据。</p><p class="dual-help">此处展示部署包内的计划与已读取的数据，不能据此判断云端任务已经启用。PBP 为确定性模型估计；比分、排名和赛周由 ESPN 轨维护。</p></div></details>`;
  }
  const api = { ages, render, schedule };
  root.JFFLDualSync = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
