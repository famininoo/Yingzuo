// Imported assets may have no character category yet; allow an explicit voice binding.
export function isCharacter(asset) {
  return /人物|角色/.test(asset.type)||!asset.type||asset.type==='其他'||!!asset.voice_media;
}

// A failed save remains a local draft; later edits take precedence on retry.
export class EditQueue {
  constructor(send, changed=()=>{}) {this.send=send;this.changed=changed;this.entries=new Map();this.inflight=null;this.running=null;}
  queue(project,shot,values) {
    const key=project+'/'+shot,old=this.entries.get(key);
    this.entries.set(key,{project,shot,values:{...old?.values,...structuredClone(values)}});
    this.changed(this.snapshot());
  }
  snapshot() {
    const entries=new Map();
    if(this.inflight)entries.set(this.inflight.project+'/'+this.inflight.shot,structuredClone(this.inflight));
    for(const [key,entry] of this.entries)entries.set(key,{...entry,values:{...entries.get(key)?.values,...structuredClone(entry.values)}});
    return [...entries.values()];
  }
  get pending() {return !!(this.inflight||this.entries.size);}
  async flush() {
    if(this.running)return this.running;
    this.running=(async()=>{
      while(this.entries.size) {
        const [key,entry]=this.entries.entries().next().value;
        this.entries.delete(key);this.inflight=entry;this.changed(this.snapshot());
        try {await this.send(entry);}
        catch(error) {
          const newer=this.entries.get(key);
          this.entries.set(key,{...entry,values:{...entry.values,...newer?.values}});
          throw error;
        }
        finally {this.inflight=null;this.changed(this.snapshot());}
      }
    })();
    try {await this.running;}finally {this.running=null;}
  }
}

export function placeReferences(existing,incoming,slot,cap) {
  const refs=[...existing],start=Math.min(slot??refs.length,refs.length);
  const replace=start<refs.length?1:0;
  if(refs.length-replace+incoming.length>cap)throw Error('可用参考槽不足，请减少图片数量或先移除不需要的图片。');
  refs.splice(start,replace,...incoming);
  return refs;
}

export function compatibleParameters(spec,values={}) {
  return Object.fromEntries((spec.fields||[]).map(f=>{
    const v=values[f.id];
    const valid=v!==undefined&&(f.type==='select'?f.options.some(o=>o.value===v):f.type==='number'?Number.isFinite(v)&&(!f.integer||Number.isInteger(v))&&(f.min===undefined||v>=f.min)&&(f.max===undefined||v<=f.max):f.type==='boolean'?typeof v==='boolean':true);
    return [f.id,valid?v:f.default];
  }));
}

export function retakeNeighbors(shots,id) {
  const index=shots.findIndex(v=>v.id===id);
  const nonempty=v=>['prompt','negative','notes','ai_request','references','first_frame','last_frame','dependency','takes','adopted'].some(k=>Array.isArray(v[k])?v[k].length:!!v[k]);
  return [shots.slice(0,index).reverse().find(nonempty),shots.slice(index+1).find(nonempty)];
}

export function formalizeParameters(current,candidate={},target) {
  const params={...current};
  if(target)params.resolution=target.resolution;
  params.lora_mystic_on=candidate.lora_mystic_on??false;
  return params;
}

export function characterVoices(assets,references=[],binding) {
  if(binding)return binding.map(b=>({asset:assets.find(a=>a.id===b.asset),picture:b.picture})).filter(x=>x.asset);
  const seen=new Set(),result=[];
  references.forEach((id,i)=>{const a=assets.find(a=>a.voice_media&&(Object.values(a.views).includes(id)||a.candidates.some(c=>c.media===id)));if(a&&!seen.has(a.id)){seen.add(a.id);result.push({asset:a,picture:i+1});}});
  return result;
}
