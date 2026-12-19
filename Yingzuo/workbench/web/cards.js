import {escape as e,button,currentShot} from './ui.js';

const template={format:'video-workbench.cards/1',name:'晨铃',script:'列车远去。值班员把窗边的小铃收进抽屉。天亮了。',cards:[
  {id:'01',title:'站台',line:'列车远去。',duration:5.2,resolution:'640',steps:5,steps_high:3,seed:1024,
   refs:[],audio:[],prompt:'0-2s. 清晨，蓝灰色站台，最后一节车厢离开画面。\n2-5.2s. 铁轨的声音慢慢消失，远处传来铃声。'},
  {id:'02',title:'值班室',line:'值班员把窗边的小铃收进抽屉。天亮了。',duration:5.2,resolution:'640',steps:5,steps_high:3,seed:1025,
   refs:[],audio:[],prompt:'0-3s. 窗边，值班员拿起一枚小铜铃，轻轻放进抽屉。\n3-5.2s. 窗外的阳光在桌面上移动。'}]};

const asText=v=>typeof v==='string'?v:JSON.stringify(v);
const delta=d=>`<div class="card-delta"><small>${e(d.label)}</small><del>${e(asText(d.before))||'空'}</del><ins>${e(asText(d.after))||'空'}</ins></div>`;
function cardPanel(row,result,index){
  const {id,status,card:c}=row;
  if(status==='error')return `<article class="card-entry issue"><strong>${e(id)} · 需核对</strong><p>${e(row.error)}</p></article>`;
  const images=c.refs.map((name,i)=>[name,'Picture '+(i+1)]);
  for(const [key,label] of [['first','首帧'],['last','尾帧']])if(c[key])images.push([c[key],label]);
  return `<article class="card-entry">
    <label class="card-pick"><input type="checkbox" data-card-index="${index}"><strong>${e(c.title)}</strong><span>${status==='new'?'新增':'更新草稿'}</span></label>
    ${c.line?`<p class="card-line">${e(c.line)}</p>`:''}
    <div class="card-plan">${e(c.duration)} 秒　·　${e(c.resolution)} 档　·　${c.steps} + ${c.steps_high} 步　·　种子 ${c.seed}${c.randomize?'（随机）':''}</div>
    ${row.adopted?'<p class="preserve">原采用版本及剪辑点继续保留。</p>':''}
    ${row.changes.map(delta).join('')}
    <div class="card-images">${images.map(([name,label])=>`<figure><img alt="${e(label)}" src="data:image/jpeg;base64,${result.images[name]}"><figcaption><b>${e(label)}</b> ${e(name)}</figcaption></figure>`).join('')}</div>
    ${c.audio.map((a,i)=>`<p class="card-meta">Audio ${i+1} → Picture ${a.picture}　${e(a.character)} · ${e(a.file)}</p>`).join('')}
    ${row.cues.length?`<ol class="card-cues">${row.cues.map(v=>`<li><time>${v.start}–${v.end}s</time><span>${e(v.action)}</span></li>`).join('')}</ol>`:''}
    <details><summary>完整提示词与备注</summary><p>${e(c.prompt)}\n${e(c.notes)}</p></details>
  </article>`;
}

function asBase64(file){
  if(file.size>64*1024*1024)throw Error('文件超过 64 MB。');
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onerror=()=>reject(Error('读取文件失败。'));
    reader.onload=()=>resolve(reader.result.split(',')[1]);
    reader.readAsDataURL(file);
  });
}

export function cardActions({S,api,modal,close,flush,load,navigate,toast,download,downloadURL}){
  const el=id=>document.getElementById(id);
  let pending;
  const promptFile=async()=>{
    await flush();
    pending=null;
    el('dialog').addEventListener('close',()=>{pending=null;},{once:true});
    modal('审阅镜头包',`<div class="card-start">
      <p>分镜和原剧本并排看，勾选想保留的镜头。导入只更新草稿。</p>
      <label class="card-input">选择 ZIP 或单份 JSON<input id="card-file" type="file" accept=".zip,.json"></label>
      <label class="card-input">选择带图片和声音的目录<input id="card-folder" type="file" multiple webkitdirectory></label>
      <small>目录根部放 cards.json，图片和声音按卡内相对路径引用。仅读取清单中列出的素材，合计最多 64 MB。</small>
      <div class="plain-row">${button('下载两镜示例','card-template','quiet small')}${button('复制给 AI 的要求','card-brief','quiet small')}</div>
      </div>`,button('返回','close-dialog','quiet'));
    for(const id of ['card-file','card-folder'])el(id).onchange=async event=>{
      try{
        const files=[...event.target.files];
        if(!files.length)return;
        const owner=S.projectId;
        let payload={project:owner};
        if(id==='card-file'&&/\.zip$/i.test(files[0].name)){
          payload.archive=await asBase64(files[0]);
        }else{
          const manifest=id==='card-file'?files[0]:files.find(f=>f.webkitRelativePath.split('/').slice(1).join('/')==='cards.json');
          if(!manifest)throw Error('找不到目录根部的 cards.json。');
          if(manifest.size>4*1024*1024)throw Error('镜头清单超过 4 MB。');
          payload.package=JSON.parse((await manifest.text()).replace(/^\uFEFF/,''));
          const names=new Set((payload.package.cards||[]).flatMap(c=>[...(c.refs||[]),c.first,c.last,...(c.audio||[]).map(a=>a.file)]));
          const wanted=files.map(f=>[f,f.webkitRelativePath.split('/').slice(1).join('/')]).filter(([,n])=>n&&names.has(n));
          if(wanted.reduce((sum,[f])=>sum+f.size,0)>64*1024*1024)throw Error('所选素材超过 64 MB。');
          payload.files=Object.fromEntries(await Promise.all(wanted.map(async([f,n])=>[n,await asBase64(f)])));
        }
        const result=await api('/api/cards/review',payload);
        if(!event.target.isConnected||!el('dialog').open||S.projectId!==owner)return;
        pending={payload,result};
        const rows=result.rows.filter(r=>r.status!=='same'),same=result.rows.length-rows.length;
        const count=rows.filter(r=>r.status!=='error').length;
        const body=`<div class="card-review"><aside><small>原剧本 · ${e(result.name)}</small><p>${e(result.script)||'未附原文'}</p>
          ${result.existing_script&&result.existing_script!==result.script?'<small>现有剧本继续保留。</small>':''}
          <div class="card-plan">${count} 张可选 · ${same} 张无变化</div>
          ${count?button('全选可用镜头','cards-all','quiet small'):''}</aside>
          <section>${rows.map((r,i)=>cardPanel(r,result,i)).join('')||'<div class="card-entry">所有镜头均与当前草稿一致，无需重复导入。</div>'}</section></div>`;
        pending.rows=rows;
        modal('审阅镜头包',body,button('重新选择','cards-open','quiet')+(count?button('接受所选镜头','cards-apply','primary','disabled id="accept-cards"'):''),true);
        el('dialog').querySelectorAll('[data-card-index]').forEach(box=>box.onchange=syncChecked);
      }catch(error){toast(error.message,true);}
      finally{event.target.value='';}
    };
  };
  const checked=()=>[...el('dialog').querySelectorAll('[data-card-index]:checked')];
  const syncChecked=()=>{
    const n=checked().length;
    el('accept-cards').disabled=n===0;
    el('accept-cards').textContent=n?'接受所选 '+n+' 张':'接受所选镜头';
  };
  return {
    'cards-open':promptFile,
    'cards-all':()=>{const boxes=el('dialog').querySelectorAll('[data-card-index]');const all=checked().length===boxes.length;boxes.forEach(b=>b.checked=!all);syncChecked();},
    'card-template':()=>download(template,'cards.json'),
    'card-brief':async()=>{
      const brief='请把下方剧本拆成镜头，返回一份 cards.json。包名稳定，修订时保留原镜头 id。按示例提供分秒动作、原句、种子和采样步数。不得虚构素材。refs 列出已有图片相对路径，依次对应 Picture 1 起。每项 audio 含 file、picture 和 character，按 Audio 1 起独立排序。first 和 last 分别为可选首尾帧路径，不占图片序号。\n'+JSON.stringify(template,null,2)+'\n剧本\n'+S.data.project.script;
      await navigator.clipboard.writeText(brief);toast('已复制格式要求与当前剧本。');
    },
    'cards-apply':async()=>{
      if(!pending||pending.payload.project!==S.projectId)throw Error('请重新选择镜头包。');
      const selected=checked().map(box=>pending.rows[Number(box.dataset.cardIndex)].id);
      const response=await api('/api/cards/apply',{...pending.payload,selected,token:pending.result.token});
      S.shotId=response.shot;S.takeId=null;pending=null;close();await load();await navigate('studio');
      toast('已接受 '+response.accepted+' 张镜头卡，未提交生成。');
    },
    'card-export':async()=>{
      await flush();const value=currentShot(S);
      const choices=S.data.project.shots.filter(s=>(s.card_name||S.data.project.title)===(value.card_name||S.data.project.title)&&(S.data.profile==='portable'||(s.recipe==='h3-draft'&&!s.resume_sampling&&s.transition!=='continue')));
      modal('导出镜头卡',`<p>勾选同组镜头卡。ZIP 含剧本、参考图片和声音，请仅在有权限的范围传递。采用片段与生成断点保留在本机。</p>
        ${choices.map(v=>`<label class="card-pick"><input type="checkbox" data-out-shot="${e(v.id)}" ${v.id===value.id?'checked':''}>${e(v.title)}</label>`).join('')}`,
        button('仅清单 JSON','card-download','quiet')+button('下载本地 ZIP','card-download','primary','data-bundle="yes"'));
    },
    'card-download':async b=>{
      const shots=[...el('dialog').querySelectorAll('[data-out-shot]:checked')].map(v=>v.dataset.outShot);
      const doc=await api('/api/cards/export',{project:S.projectId,shots});
      if(b.dataset.bundle){
        const search=new URLSearchParams({project:S.projectId});shots.forEach(v=>search.append('shot',v));
        downloadURL('/api/cards/bundle?'+search);
      }else download(doc,'cards.json');
      close();
    },
    'unbind-card':async()=>{await flush();await api('/api/cards/unbind',{project:S.projectId,shot:currentShot(S).id});await load();toast('已按素材库匹配声音，请复核 Audio 编号。');},
  };
}
