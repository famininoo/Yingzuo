import {escape as e,button,currentShot,mediaById} from './ui.js';

export function reviewActions({S,api,modal,close,flush,load,toast,render}){
  const el=id=>document.getElementById(id);
  let seam;
  const choose=async id=>{
    const owner=seam;
    const item=owner.options.find(t=>t.id===id);
    if(!item)throw Error('候选已变化，请重新打开。');
    const video=el('cut-video'),line=el('cut-note');
    video.pause();
    const start=Number.isFinite(video.currentTime)?video.currentTime:0;
    const serial=++owner.serial;
    const active=()=>owner===seam&&serial===owner.serial&&video.isConnected&&el('dialog').open;
    el('dialog').querySelectorAll('[data-cut-id]').forEach(b=>{
      b.classList.toggle('primary',b.dataset.cutId===id);
      b.setAttribute('aria-pressed',String(b.dataset.cutId===id));
    });
    video.style.visibility='hidden';
    line.textContent='正在合成接缝预览，保留原采用版本…';
    let job=await api('/api/export',{project:owner.project,mode:'preview',seam:owner.shot,variant:id});
    while(active()&&!['done','failed','cancelled'].includes(job.status)){
      await new Promise(resolve=>setTimeout(resolve,900));
      if(!active())return;
      const latest=await api('/api/state?project='+owner.project);
      job=latest.jobs.find(j=>j.id===job.id);
      if(!job)throw Error('预览任务已移出最近列表，请重新打开。');
    }
    if(!active())return;
    if(job.status!=='done')throw Error(job.error||'预览已取消。');
    video.style.visibility='';
    video.onloadedmetadata=()=>{if(active()){video.volume=.18;video.currentTime=Math.min(start,Math.max(0,video.duration-.05));}};
    video.src='/media/'+job.result.media;
    line.innerHTML=`<strong>${e(item.title)}</strong>　切点 ${owner.cut.toFixed(2)} 秒 · 备选沿用原入点。切换只影响回放。`;
  };
  return {
    'compare-seam':async b=>{
      await flush();
      const shots=S.data.project.shots.filter(v=>v.adopted),i=shots.findIndex(v=>v.id===b.dataset.id);
      if(i<1)throw Error('请先采用前后两段视频。');
      const prev=shots[i-1],current=shots[i];
      const tail=mediaById(S,prev.takes.find(t=>t.id===prev.adopted).media);
      const cut=Math.min(2,(prev.trim_out??tail.metadata.duration)-prev.trim_in);
      const options=current.takes.filter(t=>!t.archived&&!t.rejected).map(t=>{
        const tag=t.id===current.adopted?'采用版':t.snapshot?.retake_anchors?'重拍版':'备选';
        return {id:t.id,title:tag+' · '+(current.takes.indexOf(t)+1)+' '+(mediaById(S,t.media)?.title||'')};
      });
      seam={project:S.projectId,shot:current.id,options,cut,serial:0};
      modal('对照接缝',`<h3>${e(prev.title)}　→　${e(current.title)}</h3>
        <div class="clip-switch">${options.map(t=>button(e(t.title),'cut-switch','small',`data-cut-id="${t.id}"`)).join('')}</div>
        <video class="cut-monitor" id="cut-video" controls playsinline muted preload="metadata"></video>
        <div id="cut-note" class="cut-status" role="status"></div>`,
        button('从切点前一秒播放','cut-play','quiet')+button('完成','close-dialog','primary'),true);
      await choose(current.adopted);
    },
    'cut-switch':b=>choose(b.dataset.cutId),
    'cut-play':async()=>{const v=el('cut-video');if(!v.readyState)return;v.currentTime=Math.max(0,seam.cut-1);await v.play();},
    'undo-retake':async()=>{await flush();await api('/api/shot/retake-cancel',{project:S.projectId,shot:currentShot(S).id});await load();toast('已恢复重拍前的首尾帧，采用版保持不变。');},
    'origin-take':b=>{
      const origin=currentShot(S).takes.find(t=>t.id===b.dataset.id);
      if(!origin||origin.archived)throw Error('来源小样在回收站，请先恢复。');
      S.takeId=origin.id;S.candidateView='all';S.showRejected=!!origin.rejected;render();
    },
    'post-create':async()=>{
      await flush();
      const n=S.data.project.shots.filter(s=>s.adopted).length;
      modal('新建后期副本',`<p>将 ${n} 个已采用镜头复制到新的本地后期工程，保留入点、出点和顺序。后续修改互不影响。当前支持每秒 24 帧。</p>`,
        button('取消','close-dialog','quiet')+button('复制采用片段','post-copy','primary'));
    },
    'post-copy':async()=>{
      const result=await api('/api/post/create',{project:S.projectId});
      modal('后期副本已创建',`<p>已复制 ${result.count} 个片段。工程目录为 ${e(result.folder)}。</p>
        <p>请保持映作启动器运行，后期台与工作台会使用同一份本地工程目录。</p>`,button('完成','close-dialog','quiet')+
        `<a class="button primary" target="_blank" rel="noopener" href="${e(result.url)}">打开后期台 ↗</a>`);
    }
  };
}
