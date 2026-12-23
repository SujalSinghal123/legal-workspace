const ask=(q,v='')=>prompt(q,v);
function paraTools(n,c){const i=()=>S.mine.indexOf(c);
 n.push(el('button','＋ Para',()=>{S.mine.splice(i()+1,0,{id:'n'+crypto.randomUUID().slice(0,8),text:'New paragraph',style:'Normal'});return render()}),
  el('button','↑ Move',()=>{const k=i();if(k>0)[S.mine[k-1],S.mine[k]]=[S.mine[k],S.mine[k-1]];return render()}),
  el('button','🗑',()=>{S.mine.splice(i(),1);return render()}),el('small',' '+(c.style||'')))}
async function download(url,name){const r=await fetch(url,{headers:{Authorization:'Bearer '+T}});if(!r.ok)throw Error('Not available');const a=el('a');a.href=URL.createObjectURL(await r.blob());a.download=name;a.click()}
files=async function(c){const m=c.matter,base='/cases/'+m,list=await api(base+'/files'),pick=el('input');pick.type='file';pick.accept='.pdf,.docx';
 const n=[el('h3','Files — '+m)];
 for(const f of list){n.push(el('div',(f.folder?f.folder+'/':'')+f.name),el('button','Download',()=>download('/files/'+f.id,f.name)),
  el('button','Move/Rename',async()=>{const folder=ask('Folder path (A/B)',f.folder),name=ask('Name',f.name);if(folder!=null&&name){await api('/files/'+f.id,{folder,name});await files(c)}}));
  if(f.name.endsWith('.pdf'))n.push(el('button','Preview',async()=>{const r=await fetch('/files/'+f.id,{headers:{Authorization:'Bearer '+T}});const fr=el('iframe');fr.style.cssText='width:100%;height:400px';fr.src=URL.createObjectURL(new Blob([await r.arrayBuffer()],{type:'application/pdf'}));$('files').append(fr)}));
  else n.push(el('button','Open in editor',async()=>{await api(`/files/${f.id}/import`,{});await home()}))}
 n.push(pick,el('button','Upload',async()=>{const f=pick.files[0];if(!f)return;const data=await new Promise(res=>{const r=new FileReader();r.onload=()=>res(r.result.split(',')[1]);r.readAsDataURL(f)});
  await api(base+'/files',{name:f.name,data,folder:ask('Folder (optional)')||'',replaces:ask('ID of file it replaces (optional, e.g. file-01)')||null});await files(c)}),el('br'),
  el('button','Review table',()=>showTable(m)),el('button','Team & activity',()=>team(m)),el('button','AI context',()=>ctx(m)),
  el('button','Export DOCX',()=>download(`/branches/${S.id}/export`,'draft.docx')),el('button','History',history));
 const out=el('div');out.id='out';fill('files',...n,out)};
async function showTable(m){const t=await api(`/cases/${m}/table`),n=[el('h3','Review table')];
 for(const r of t.rows){n.push(el('h4',r.field+': '+r.status));r.values.forEach(v=>n.push(el('p',`${v.value} — ${v.file} ${v.label}: “${v.sentence}”`)));
  r.corrections.forEach(x=>n.push(el('p',`Lawyer correction by ${x.name}: ${x.value} (not partner approval)`)));
  n.push(el('button','Add correction',async()=>{const value=ask('Correct value');if(value){await api(`/cases/${m}/table`,{field:r.field,value});await showTable(m)}}))}
 t.unavailable.forEach(x=>n.push(el('p',x.file+': '+x.label)));fill('out',...n)}
async function team(m){const d=await api(`/cases/${m}/members`),n=[el('h3','Team')];
 d.members.forEach(x=>n.push(el('div',x.name+' — '+x.role),el('button','Change role',async()=>{const role=ask('partner / editor / invited_reviewer',x.role);if(role){await api(`/cases/${m}/members/${x.id}`,{role});await team(m)}}),
  el('button','Remove',async()=>{if(confirm('Remove '+x.name+'?')){await api(`/cases/${m}/members/${x.id}`,null,'DELETE');await team(m)}})));
 n.push(el('button','Invite',async()=>{const email=ask('Email'),role=ask('Role','invited_reviewer');if(email&&role)ask('Copy invite token (24h, single use)',(await api(`/cases/${m}/invites`,{email,role})).token)}),el('h4','Recent activity'));
 d.activity.forEach(a=>n.push(el('div',`${a.name}: ${a.action} (${a.ref})`)));fill('out',...n)}
async function ctx(m){const list=await api(`/cases/${m}/context`),edit=async x=>{const text=ask('Instruction (empty = delete)',x.text);if(text==null)return;await api(`/cases/${m}/context`,{id:x.id,text,source:ask('Source',x.source)||''});await ctx(m)};
 fill('out',el('h3','AI case instructions'),...list.map(x=>el('button',x.text+' — '+x.source,()=>edit(x))),el('button','Add',()=>edit({text:'',source:''})))}
async function history(){const b=await api('/branches/'+S.id),n=[el('h3','History'),el('button','↶ Undo last save',async()=>{if(dirty())throw Error('Wait for Saved');const h=await api('/branches/'+S.id),cur=h.history.find(v=>v.id===h.head);if(!cur.p1)throw Error('Nothing to undo');await api(`/branches/${S.id}/restore`,{version:cur.p1,base:h.head});await history()})];
 b.history.reverse().forEach(v=>n.push(el('div',`${v.id} · ${v.author} · ${v.note}`),el('button','Compare',async()=>{const old=map(await api('/versions/'+v.id)),now=map(S.base);
   fill('out',el('h3','Changes since '+v.id),...Object.keys({...old,...now}).filter(k=>old[k]!==now[k]).map(k=>el('p',`Then: ${old[k]??'(absent)'} → Now: ${now[k]??'(absent)'}`)),el('button','Back',history))}),
  el('button','Branch from here',async()=>{const name=ask('Branch name');if(name){await openBranch((await api(`/docs/${docId}/branches`,{name,from_version:v.id})).id);await history()}}),
  el('button','Restore',async()=>{if(dirty())throw Error('Wait for Saved');await api(`/branches/${S.id}/restore`,{version:v.id,base:S.head});await history()})));fill('out',...n)}
const inv=el('button','Accept invite',async()=>{const token=ask('Invite token');if(token){await api('/invites/accept',{token});await home()}});document.querySelector('header').append(inv);
