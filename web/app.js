const $=id=>document.getElementById(id);
let leads=[], rawRows=[], selected=null, page=1, active=null, connected=false, generation=0, lastPage=null, liveEnabled=false, fetchController=null;
let hosted = false;
const dateText=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
function indiaDay(date=new Date()){return new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(date)}
function showDate(v){if(!v)return '—';const text=String(v).replace(' ','T');const d=new Date(/[zZ]$|[+-]\d\d:\d\d$/.test(text)?text:text+'Z');return Number.isNaN(+d)?String(v):dateText.format(d)}
function text(v){return v===null||v===undefined||v===''?'—':typeof v==='object'?JSON.stringify(v):String(v)}
function el(tag,value,cls){const e=document.createElement(tag);if(value!==undefined)e.textContent=value;if(cls)e.className=cls;return e}
async function api(path,options={}){const r=await fetch(path,{...options,headers:{'Content-Type':'application/json',...options.headers}});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:'Request failed. Check the inputs and retry.');return data}
function name(row){return [row.FirstName,row.LastName].filter(Boolean).join(' ')||'Unnamed lead'}
function detail(row){selected=LeadData.key(row);$('details').replaceChildren(el('h2','Lead details'),el('h3',name(row)),el('p',text(row.ProspectStage)));const dl=el('dl');for(const [key,value]of Object.entries(row)){if(value===null||value===undefined||value==='')continue;dl.append(el('dt',key),el('dd',text(value)))}$('details').append(dl);render()}
function render(){const q=$('query').value.trim().toLowerCase();const shown=leads.filter(r=>!q||Object.values(r).some(v=>text(v).toLowerCase().includes(q)));$('count').textContent=shown.length;$('rows').replaceChildren();$('empty').hidden=shown.length>0;$('empty').textContent=q?'No loaded leads match your search. Clear the search or load more records.':'No leads match this range. Try widening the dates or switching to live data.';for(const r of shown){const tr=el('tr');if(LeadData.key(r)===selected)tr.className='selected';const first=el('td');const button=el('button',name(r),'leadButton');button.onclick=()=>detail(r);first.append(el('small',r.ProspectAutoId?'#'+r.ProspectAutoId:'ID: '+text(r.ProspectID)),button,el('small',text(r.Phone||r.Mobile||r.EmailAddress)));const stage=el('td');stage.append(el('span',text(r.ProspectStage),'stage'));const sport=el('td',text(r.mx_Sport));sport.append(el('small',text(r.mx_Training_Centre)));const owner=el('td',text(r.OwnerIdName));tr.append(first,stage,sport,owner,el('td',showDate(r.ModifiedOn)));$('rows').append(tr)}}
function resultScope(data,missing=0){
const partial=data.source==='sample'||data.has_more||data.limit_reached;
$('scope').textContent=(data.source==='sample'?'Saved sample':'Live LeadSquared')+` · ${leads.length} unique leads · ${rawRows.length} source rows loaded`+(data.total==null?'':` of ${data.total} matching rows`)+(partial?' · Partial results':' · All available pages loaded')+(missing?` · ${missing} rows without identifiers excluded`:'');
$('newLeadsNote').textContent='Created in range · '+(partial?'partial unique modified results':'unique modified results');
$('more').hidden=!data.has_more;$('loadAll').hidden=!data.has_more;
}
async function load(more=false,all=false){
if(!more&&!$('filters').reportValidity())return;
const params=more?active:{start:$('start').value,end:$('end').value,source:$('source').value};if(!params)return;
if(params.start>params.end){$('message').textContent='Start date must be on or before end date.';return}
if(params.source==='live'&&!liveEnabled){$('message').textContent='Live fetching is stopped. Click Start live fetching to continue.';return}
if(params.source==='live'&&!connected){$('connection').hidden=false;$('message').textContent='Configure your keys in .env using python setup_env.py, then refresh this page.';return}
if(fetchController)fetchController.abort();fetchController=new AbortController();const controller=fetchController;
const run=++generation;let next=more?page+1:1;
$('liveState').textContent=params.source==='live'?'Fetching live leads…':'Loading saved sample…';headerFetchState(params.source==='live'?'Fetching…':'Saved sample');
$('search').disabled=true;$('more').disabled=true;$('loadAll').disabled=true;$('message').textContent='Loading unique leads…';
try{
 do{
  const data=await api('/api/leads?'+new URLSearchParams({...params,page:next}),{signal:controller.signal});if(run!==generation)return;
  if(!more&&next===1){rawRows=[];selected=null;$('details').replaceChildren(el('h2','A closer look'),el('p','Select a unique lead to explore its populated fields. Details show raw API values.'))}
  rawRows.push(...data.leads);const result=LeadData.unique(rawRows);leads=result.rows;active=params;page=next;lastPage=data;
  resultScope(data,result.missing);overview();render();
  $('message').textContent=data.limit_reached?'API limit reached. These are partial unique results; narrow the dates for complete counts.':all&&data.has_more?`Loading page ${next+1} · ${leads.length} unique leads so far…`:'';
  if(!all||!data.has_more)break;
  next++;await new Promise(resolve=>setTimeout(resolve,250));
 }while(run===generation);
}catch(e){if(run!==generation||e.name==='AbortError')return;$('message').textContent=e.message+(leads.length?' Loaded unique results remain displayed; the range may be incomplete.':'');if(!leads.length)$('scope').textContent='Search failed. Retry the selected range.'}
finally{if(run===generation){fetchController=null;headerFetchState(liveEnabled?'Ready':'Stopped');$('search').disabled=false;$('more').disabled=false;$('loadAll').disabled=false;$('liveState').textContent=liveEnabled?'Ready · fetch more when needed':'Stopped · start when you want to fetch'}}
}
function headerFetchState(state){
 const enabled=connected&&liveEnabled;
 $('connectionLabel').textContent=enabled?'LeadSquared connected':'LeadSquared disconnected';
 $('connectionToggle').classList.toggle('offline',!enabled);
 $('connectionToggle').setAttribute('aria-pressed',String(enabled));
 $('connectionToggle').title=enabled?'Click to pause live fetching':connected?'Click to resume live fetching':'Configure API keys in Settings';
}
function stopLive(){
 liveEnabled=false;headerFetchState('Stopped');if(!hosted&&window.CRM)window.CRM.stop();generation++;if(fetchController)fetchController.abort();fetchController=null;
 $('startLive').disabled=false;$('stopLive').disabled=true;
 $('search').disabled=false;$('more').disabled=false;$('loadAll').disabled=false;
 $('liveState').textContent='Stopped · loaded results kept';
 $('message').textContent='Live fetching stopped. No further pages will be fetched. Loaded results are preserved.';
 if(lastPage&&lastPage.has_more)$('scope').textContent+=' · Fetching stopped';
}
$('startLive').onclick=()=>{
 if(!connected){$('connection').hidden=false;$('message').textContent='Configure your API keys before starting live fetching.';return}
 liveEnabled=true;headerFetchState('Ready');if(!hosted&&window.CRM)window.CRM.start();$('startLive').disabled=true;$('stopLive').disabled=false;$('source').value='live';
 load(false);
};
$('stopLive').onclick=stopLive;

$('filters').onsubmit=e=>{e.preventDefault();load()};$('more').onclick=()=>load(true);$('loadAll').onclick=()=>load(true,true);$('query').oninput=render;
function preset(days){$('end').value=indiaDay();$('start').value=indiaDay(new Date(Date.now()-(days-1)*86400000));load()}

function connectionState(value){connected=value;headerFetchState()}
$('connectionToggle').onclick=()=>{
 if(liveEnabled){stopLive();return}
 if(!connected){$('connection').hidden=false;$('message').textContent='Configure your API keys in Settings to connect LeadSquared.';return}
 $('livePreview').open=true;$('startLive').onclick();
};
$('navSettings').onclick=()=>{$('connection').hidden=!$('connection').hidden;window.scrollTo({top:0,behavior:'smooth'})};
$('helpButton').onclick=()=>{$('helpPanel').hidden=!$('helpPanel').hidden};
document.addEventListener('keydown',e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();$('query').focus()}});
function chooseRange(kind){const today=indiaDay();const [y,m,d]=today.split('-').map(Number);const base=new Date(Date.UTC(y,m-1,d,12));let from=new Date(base),to=new Date(base);if(kind==='yesterday'){from.setUTCDate(d-1);to=new Date(from)}else if(kind==='7'||kind==='30'){from.setUTCDate(d-Number(kind)+1)}else if(kind==='month'){from.setUTCDate(1)}else if(kind==='lastMonth'){from=new Date(Date.UTC(y,m-2,1,12));to=new Date(Date.UTC(y,m-1,0,12))}else if(kind==='august'){from=new Date(Date.UTC(m<8?y-1:y,7,1,12))}$('start').value=from.toISOString().slice(0,10);$('end').value=to.toISOString().slice(0,10);document.querySelectorAll('[data-range]').forEach(b=>{b.classList.toggle('chosen',b.dataset.range===kind);b.setAttribute('aria-pressed',String(b.dataset.range===kind))});load()}
document.querySelectorAll('[data-range]').forEach(b=>b.onclick=()=>chooseRange(b.dataset.range));
for(const id of ['start','end'])$(id).addEventListener('change',()=>document.querySelectorAll('[data-range]').forEach(b=>{b.classList.remove('chosen');b.setAttribute('aria-pressed','false')}));
function overview(){if(!active)return;
const start=active.start,end=active.end;const fresh=leads.filter(r=>Number.isFinite(LeadData.timestamp(r.CreatedOn))&&indiaDay(new Date(LeadData.timestamp(r.CreatedOn)))>=start&&indiaDay(new Date(LeadData.timestamp(r.CreatedOn)))<=end).length;
$('newLeads').textContent=fresh.toLocaleString();$('trials').textContent=leads.filter(r=>r.mx_Trial_Date||r.mx_New_Trial_Date).length.toLocaleString();
const counts=new Map();for(const r of leads){if(!Number.isFinite(LeadData.timestamp(r.ModifiedOn)))continue;const day=indiaDay(new Date(LeadData.timestamp(r.ModifiedOn)));counts.set(day,(counts.get(day)||0)+1)}
const first=new Date(start+'T12:00:00Z'),last=new Date(end+'T12:00:00Z');const days=Math.round((last-first)/86400000)+1;const step=Math.max(1,Math.ceil(days/60));let bins=[];for(let offset=0;offset<days;offset+=step){let value=0;for(let j=offset;j<Math.min(offset+step,days);j++){const key=new Date(+first+j*86400000).toISOString().slice(0,10);value+=counts.get(key)||0}bins.push({day:new Date(+first+offset*86400000).toISOString().slice(0,10),value})}
const ns='http://www.w3.org/2000/svg';const svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 1100 210');svg.setAttribute('role','img');svg.setAttribute('aria-label',`Modified leads by ${step===1?'day':step+'-day group'}, based on ${leads.length} loaded records`);
function shape(tag,attrs,content){const e=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))e.setAttribute(k,v);if(content!==undefined)e.textContent=content;svg.append(e);return e}
const max=Math.max(4,...bins.map(b=>b.value));const cap=Math.ceil(max/4)*4;for(let i=0;i<=4;i++){const y=20+i*37;shape('line',{x1:44,y1:y,x2:1080,y2:y,stroke:'var(--chart-grid)' ,'stroke-width':1});shape('text',{x:32,y:y+4,'text-anchor':'end',fill:'var(--chart-label)' ,'font-size':11},Math.round(cap*(4-i)/4))}
const points=bins.map((b,i)=>[44+i*1036/Math.max(1,bins.length-1),168-b.value/cap*148]);if(points.length){shape('path',{d:'M'+points.map(p=>p.join(',')).join(' L')+' L'+points[points.length-1][0]+',168 L44,168 Z',fill:'var(--chart-fill)' });shape('polyline',{points:points.map(p=>p.join(',')).join(' '),fill:'none',stroke:'var(--chart-line)' ,'stroke-width':2.5});points.forEach((p,i)=>{const dot=shape('circle',{cx:p[0],cy:p[1],r:3,fill:'var(--chart-line)' });const title=document.createElementNS(ns,'title');title.textContent=`${bins[i].day}: ${bins[i].value} modified leads`;dot.append(title)});const every=Math.max(1,Math.ceil(bins.length/7));bins.forEach((b,i)=>{if(i%every===0||i===bins.length-1)shape('text',{x:points[i][0],y:196,'text-anchor':i===0?'start':i===bins.length-1?'end':'middle',fill:'var(--chart-label)' ,'font-size':11},b.day.slice(8)+'/'+b.day.slice(5,7))})}$('chart').replaceChildren(svg)}
async function init() {
 $('start').value = indiaDay(new Date(Date.now() - 6 * 86400000));
 $('end').value = indiaDay();
 $('startLive').disabled = false;
 $('stopLive').disabled = true;
 $('liveState').textContent = 'Live fetching is off · saved CRM data remains available';
 try {
  const status = await api('/api/status');
  hosted = Boolean(status.hosted);
  $('hostedSignOut').hidden = !hosted;
  if (hosted && status.connected) {
   liveEnabled = true;
   $('source').value = 'live';
   $('startLive').disabled = true;
   $('stopLive').disabled = false;
   $('liveState').textContent = 'Connected · choose a date range to fetch leads';
   if (window.CRM) window.CRM.startHosted?.();
   else document.addEventListener('DOMContentLoaded', () => window.CRM?.startHosted(), {once: true});
  }
  connectionState(status.connected);
 } catch (error) {
  $('message').textContent = error.message;
 }
 $('livePreview').addEventListener('toggle', () => {
  if (!$('livePreview').open && liveEnabled) stopLive();
 });
}
init();
