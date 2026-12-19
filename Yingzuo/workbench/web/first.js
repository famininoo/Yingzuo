import {button,escape as e} from './ui.js';

export function firstActions({S,api,modal,close,flush,openProject,toast,download}){
  let card;
  return {
    'open-pilot':async()=>{
      await flush();
      card=await api('/pilot.json');
      const item=card.cards[0], recipes=S.data.recipes.filter(r=>r.adapter==='astra'&&r.mode!=='uhd');
      modal('试拍一镜 · '+e(card.name),`<p>${e(card.script)}</p>
        <div class="pilot-cues">${item.prompt.split('\n').map(v=>`<p>${e(v)}</p>`).join('')}</div>
        <label class="field"><span class="field-label">生成方案</span>
        <select id="pilot-recipe">${recipes.sort((a,b)=>a.mode==='draft'?-1:1).map(r=>`<option value="${e(r.id)}" ${r.mode==='draft'?'selected':''}>${e(r.name)} · ${r.output.width} × ${r.output.height}${!S.data.engine.offline&&!r.readiness.ready?'（缺少依赖）':''}</option>`).join('')}</select></label>
        <div class="pilot-notice">${S.data.engine.offline?'离线可编辑、导入和检查结构。需要实拍时请在启动器连接引擎。':'此处只准备镜头。在制作页点击生成才会使用显卡。'}<br>时长 73 帧，约 3.04 秒 · 种子 ${item.seed} · 无需参考图</div>`,
        button('下载镜头卡','save-pilot','quiet')+button('新建试拍作品','create-pilot','primary'));
    },
    'save-pilot':()=>download(card,'cards.json'),
    'create-pilot':async()=>{
      const recipe=document.getElementById('pilot-recipe').value;
      const project=(await api('/api/projects',{title:card.name+' · 试拍'})).id;
      const payload={project,package:card};
      const review=await api('/api/cards/review',payload);
      if(review.rows[0].error)throw Error(review.rows[0].error);
      const result=await api('/api/cards/apply',{...payload,token:review.token,selected:[card.cards[0].id]});
      if(recipe!=='h3-draft')await api('/api/shot/scheme',{project,shot:result.shot,recipe});
      close();await openProject(project);toast('试拍卡已就位。可以先检查输入，也可以编辑内容。');
    },
  };
}
