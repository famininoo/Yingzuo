import {escape as e,button,seedButton} from './ui.js';

export function duration(value){
  if(value==null||!Number.isFinite(Number(value)))return '估计中';
  const seconds=Math.max(0,Math.round(value));
  if(seconds<60)return seconds+'秒';
  if(seconds<3600)return Math.floor(seconds/60)+'分'+String(seconds%60).padStart(2,'0')+'秒';
  return Math.floor(seconds/3600)+'小时'+Math.floor(seconds%3600/60)+'分';
}
export const remaining = t => t?.remaining!=null?'约剩 '+duration(t.remaining):'剩余时间估计中';
export function queueLabel(q){
  const current=q.running.find(i=>i.kind==='generation')||q.running[0];
  return {title:`任务队列 · ${q.running.length?'运行 '+q.running.length:'空闲'}${q.pending.length?' / 等待 '+q.pending.length:''}`,
    detail:current?`${current.timing.elapsed!=null?'已用 '+duration(current.timing.elapsed)+' · ':''}${remaining(current.timing)}`:
      q.pending.length?'排队等待中':q.offline?'离线审阅 · CPU 剪辑':q.connected?'生成引擎就绪':q.starting?'生成引擎正在启动…':'生成引擎未连接'};
}
function row(item,index){
  const t=item.timing||{},running=item.status==='running';
  const progress=t.max>1&&t.value!=null?Math.min(100,Math.max(0,t.value/t.max*100)):null;
  const batch=item.batch?`第 ${item.batch.index}/${item.batch.count} 抽 · `:'';
  return `<article class="queue-item ${running?'active':''}"><div class="queue-item-head"><div><small>${e(item.project_title)}</small><strong>${running?'':'<span class="queue-order">'+(index+1)+'</span>'}${e(item.title)}${item.batch?` <span class="queue-batch">${item.batch.index}/${item.batch.count} 抽</span>`:''}</strong></div>${button(running?'中断':'移出队列','queue-cancel',running?'danger small':'quiet small',`data-id="${e(item.id)}" data-source="${e(item.source)}" aria-label="${running?'中断':'移出队列'} ${e(item.title)}${batch?' '+e(batch):''}" ${item.can_cancel?'':'disabled'}`)}</div><p class="queue-phase">${e(t.phase)}${progress!=null?` <span>${e(t.value)} / ${e(t.max)} 步</span>`:''}</p>${progress!=null?`<progress max="100" value="${progress}" aria-label="当前阶段进度"></progress>`:running?'<div class="queue-working" aria-hidden="true"></div>':''}<div class="queue-time">${running?`<span>${t.observed?'本页已观察':'已运行'} <b>${duration(t.elapsed)}</b></span><span>${remaining(t)}</span>`:`<span>${item.wait_seconds!=null?'预计等待约 '+duration(item.wait_seconds):'等待前面的任务'}</span><span>${item.expected_seconds?'单次约 '+duration(item.expected_seconds):'耗时待学习'}</span>`}</div>${running&&t.range?`<p class="queue-estimate">预计剩余范围 ${duration(t.range[0])}–${duration(t.range[1])}</p>`:''}${running&&t.remaining==null&&t.phase_remaining!=null?`<p class="queue-estimate">当前阶段约 ${duration(t.phase_remaining)}；整段耗时仍在学习</p>`:''}${running?`<p class="queue-basis">${e(t.basis||'正在学习本方案耗时')}</p>`:''}${item.error?`<p class="queue-error">${e(item.error)}</p>`:''}${item.seed!=null?`<small class="queue-seed">${seedButton(item.seed)} · ${e(item.recipe)}</small>`:''}</article>`;
}
export function queueBody(q){
  return `${q.offline?'<div class="queue-offline">离线审阅模式仅检查输入结构，支持本地剪辑与导出。</div>':!q.connected&&q.profile==='portable'?'<div class="queue-offline">未连接生成引擎。请在启动器中检查端口和外部引擎。</div>':!q.connected?`<div class="queue-offline"><p>生成引擎暂未连接。已提交的任务保留，恢复后继续核对。</p>${q.starting?'正在启动…':button('启动生成引擎','start-engine','quiet small')}</div>`:''}
  ${q.running.length?`<div class="queue-section-title">正在运行 · ${q.running.length}</div>${q.running.map(row).join('')}`:''}
  ${q.pending.length?`<div class="queue-section-title">排队等待 · ${q.pending.length}</div>${q.pending.map(row).join('')}`:''}
  ${!q.running.length&&!q.pending.length?'<div class="queue-empty">当前没有等待或运行的任务。<p>生成后在这里查看进度，无需打开画布。</p></div>':''}
  ${q.recent.length?`<details class="queue-history"><summary>最近结束的任务 · ${q.recent.length}</summary>${q.recent.map(i=>`<div class="queue-recent"><strong>${e(i.title)}${i.batch?` · 第${i.batch.index}抽`:''}</strong><span>${({done:'已完成',failed:'失败',cancelled:'已取消'})[i.status]}${i.seconds!=null?' · '+duration(i.seconds):''}</span><small>${e(i.project_title)}</small>${i.error?`<p class="queue-error">${e(i.error)}</p>`:''}</div>`).join('')}</details>`:''}
  <p class="queue-footnote">预计时间结合当前阶段实测步速与本机同方案历史，分辨率、步数、时长和参考图数量分别学习。首次生成、模型冷启动或速度异常时，估计会随进度更新。</p>`;
}
