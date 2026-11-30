/* API-backed CRM views and compact, server-side column filters. */
(function(){
const byId=id=>document.getElementById(id);
let view='master',page=1,pages=1,searchTimer,requestId=0,pollTimer,enabled=false,lastSignature='',pendingResume=false,summaryRequest=0;
let appliedRange=null;
let hostedState=null, hostedTimer, hostedInFlight=false;
let columnFilters={},filterRun=0,filterSearchTimer,filterAnchor=null,filterColumn='',savedRefreshPending=false;
function node(tag,value){const e=document.createElement(tag);if(value!==undefined)e.textContent=value;return e}
async function request(url,options){const response=await fetch(url,options);const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'The request failed. Retry.');return data}
function display(value){if(value===null||value===undefined||value==='')return '';if(typeof value==='string'&&/^\d{4}-\d{2}-\d{2}T/.test(value)){const [date,time]=value.split('T');return date.split('-').reverse().join('-')+(time==='00:00:00'?'':' '+time)}return String(value)}
function filterIcon(){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');svg.setAttribute('viewBox','0 0 16 16');svg.setAttribute('aria-hidden','true');path.setAttribute('d','M2 3h12L9.5 8.5v4l-3 1v-5Z');svg.append(path);return svg}
async function rows({quiet=false}={}){
 const current=++requestId,wrap=document.querySelector('.crmTableWrap'),scrollLeft=wrap.scrollLeft,scrollTop=wrap.scrollTop;if(!quiet)byId('crmScope').textContent='Loading API records...';
 try{
  const params=new URLSearchParams({view,page,q:byId('query').value,filters:JSON.stringify(columnFilters)});
  const data=await request('/api/crm/rows?'+params);if(current!==requestId)return;
  if(quiet&&!byId('crmColumnFilter').hidden){savedRefreshPending=true;return}
  pages=data.pages;if(page>pages){page=pages;return rows({quiet})}const head=node('tr');
  for(const col of data.columns){const th=node('th'),label=node('span',col),button=node('button');button.type='button';button.className='crmHeaderFilter'+(columnFilters[col]?' isFiltered':'');button.append(filterIcon());button.setAttribute('aria-label',`Filter ${col}`);button.setAttribute('aria-haspopup','dialog');button.setAttribute('aria-expanded','false');button.onclick=()=>openColumnFilter(col,button);th.append(label,button);head.append(th)}
  byId('crmHead').replaceChildren(head);const fragment=document.createDocumentFragment();
  for(const row of data.rows){const tr=node('tr');for(const col of data.columns){const td=node('td',display(row[col]));td.title=display(row[col]);tr.append(td)}fragment.append(tr)}
  byId('crmBody').replaceChildren(fragment);byId('crmEmpty').hidden=data.rows.length>0;
  if(quiet){wrap.scrollLeft=scrollLeft;wrap.scrollTop=scrollTop}
  byId('crmScope').textContent=`${data.total.toLocaleString()} ${view==='master'?'history rows':'unique leads'} · ${data.columns.length} columns`;
  byId('crmPage').textContent=`Page ${data.page} of ${pages} · 100 rows per page`;
  byId('crmPrev').disabled=page<=1;byId('crmNext').disabled=page>=pages;
  const crmVisible = !document.body.matches('.sportsView,.enrollmentsView,.referralSpendView');
  byId('masterTab').setAttribute('aria-pressed',String(view==='master'&&crmVisible));byId('uniqueTab').setAttribute('aria-pressed',String(view==='unique'&&crmVisible));
 }catch(error){if(current!==requestId)return;byId('crmScope').textContent=error.message;if(quiet){window.dispatchEvent(new CustomEvent('crm:refreshfailed'));return}byId('crmBody').replaceChildren();byId('crmEmpty').hidden=true;byId('crmPage').textContent='Report unavailable';byId('crmPrev').disabled=true;byId('crmNext').disabled=true}
}
let lastCompletedSync=null;
function renderLastSync(){
 const label=byId('lastSyncTime');
 const progress=hostedState&&hostedState.state!=='complete'?hostedState.message+' · ':'';
 if(!lastCompletedSync){label.textContent=progress+'No completed sync yet';return}
 const stamp=new Date(lastCompletedSync);if(Number.isNaN(stamp.getTime())){label.textContent='Last sync time unavailable';return}
 const minutes=Math.max(0,Math.floor((Date.now()-stamp.getTime())/60000));
 const age=minutes<1?'just now':minutes<60?`${minutes} min ago`:minutes<1440?`${Math.floor(minutes/60)} hr ${minutes%60} min ago`:`${Math.floor(minutes/1440)} days ago`;
 label.textContent=progress+'Last completed sync '+stamp.toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'})+' IST · '+age;
 label.title='Last completed lead-record sync. Activity enrichment is disabled; saved activity values may be older.';
}
setInterval(renderLastSync,60000);
async function refreshSummary({background=false}={}){
 clearTimeout(pollTimer);const run=++summaryRequest;
 try{
  const {start,end}=appliedRange||{start:byId('crmStart').value,end:byId('crmEnd').value};
  if((start&&!end)||(!start&&end)||start>end)throw Error('Choose a valid date range.');
  const data=await request('/api/crm/summary?'+new URLSearchParams({start,end}));if(run!==summaryRequest)return;
  for(const [id,key]of [['metricToday','new_unique'],['metricYesterday','previous_new_unique'],['metricTotal','modified_unique'],['metricRaw','master_rows']])byId(id).textContent=data.range[key]===null?'—':data.range[key].toLocaleString();
  lastCompletedSync=data.completed_at;renderLastSync();
  const sync=hostedState||data.sync,complete=Boolean(data.completed_at),running=sync.state==='running';const asOf=complete?new Date(data.completed_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}):'initial sync pending';
  byId('dateSummary').textContent=`Live LeadSquared - ${start?start+' to '+end:'all history'} - India Standard Time`;
  document.querySelector('.referenceNotice').textContent=sync.state==='error'?sync.message:running?`${sync.message} - ${complete?'Updating saved API data':'Initial counts are partial until all pages finish'}.`:`${enabled||hostedState?'Live LeadSquared':'Fetching paused'} - last completed sync: ${asOf}${complete?' IST':'. Counts are partial.'}`;
  byId('crmCoverage').textContent=`${data.total_unique.toLocaleString()} distinct Lead Numbers from live API data and preserved manual records. Overview cards use the date range above; table filters are independent. Deleted or inaccessible leads may remain in saved history. Phone Call, trial, registration and payment fields use their latest recorded activities after sync. Activity enrichment is disabled. Saved payment, call, trial, registration and task values may be older than the lead sync timestamp. Opportunity status does not replace call outcomes. Unique Leads retains observed Trail Done under workbook rules. Manual fields are preserved.`;
  byId('crmBatches').replaceChildren(...data.batches.map(b=>node('p',`${b.name} - ${b.rows.toLocaleString()} changed records - ${b.imported_at.slice(0,19).replace('T',' ')}`)));
  byId('crmImportStatus').textContent=sync.message;
  document.querySelectorAll('.metrics h2 small').forEach(b=>{b.textContent=sync.state==='error'?'Sync error':!complete?(running?'Syncing':'Partial'):running?'Updating':'API data'});
  const signature=data.master_rows+':'+sync.state;if(signature!==lastSignature){lastSignature=signature;if(byId('crmColumnFilter').hidden){savedRefreshPending=false;rows({quiet:background})}else savedRefreshPending=true}
  if(enabled&&pendingResume&&sync.state==='paused'){const result=await request('/api/crm/sync/start',{method:'POST'});pendingResume=result.state==='paused';pollTimer=setTimeout(refreshSummary,2000)}
  else if(running&&!hostedState)pollTimer=setTimeout(refreshSummary,2000);
  else if(enabled&&sync.state==='complete')pollTimer=setTimeout(()=>window.CRM.start(),60000);
 }catch(error){byId('crmImportStatus').textContent=error.message;if(background)window.dispatchEvent(new CustomEvent('crm:refreshfailed'));if(enabled)pollTimer=setTimeout(refreshSummary,5000)}
}
window.addEventListener('crm:datachanged',()=>{lastSignature='';refreshSummary({background:true})});
async function syncHosted(){
 clearTimeout(hostedTimer);
 if(document.hidden||hostedInFlight)return;
 hostedInFlight=true;
 let retry=60;
 try{
  const response=await fetch('/api/crm/sync/start',{method:'POST'});
  if(response.status===401){hostedState={state:'error',message:'Sign in again to resume live sync.'};return}
  retry=Math.max(60,Number(response.headers.get('Retry-After'))||0);
  const result=await response.json();
  if(!response.ok)throw Error(result.detail||'LeadSquared refresh failed. Saved data remains available.');
  hostedState=result;
  retry=result.retry_seconds;
 }catch(error){
  hostedState={state:'error',message:error instanceof SyntaxError?'LeadSquared refresh failed. Saved data remains available.':error.message};
 }finally{
  hostedInFlight=false;
  byId('crmImportStatus').textContent=hostedState.message;
  renderLastSync();
  if(hostedState.state==='complete')refreshSummary({background:true});
 }
 if(!document.hidden)hostedTimer=setTimeout(syncHosted,retry*1000);
}
function startHosted(){
 if(hostedState)return;
 hostedState={state:'running',message:'Refreshing saved LeadSquared data…'};
 byId('crmImportStatus').textContent=hostedState.message;
 renderLastSync();
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)syncHosted()});
 window.addEventListener('online',syncHosted);
 syncHosted();
}
window.CRM={startHosted,async start(){enabled=true;clearTimeout(pollTimer);try{const result=await request('/api/crm/sync/start',{method:'POST'});pendingResume=result.state==='paused';refreshSummary()}catch(error){byId('crmImportStatus').textContent=error.message}},async stop(){enabled=false;pendingResume=false;clearTimeout(pollTimer);try{await request('/api/crm/sync/stop',{method:'POST'});refreshSummary()}catch(error){byId('crmImportStatus').textContent=error.message}}};
function selectRange(kind,fetchRows=true){
 const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());const [year,month,day]=today.split('-').map(Number);
 let from=new Date(Date.UTC(year,month-1,day,12)),to=new Date(from);
 if(kind==='yesterday'){from.setUTCDate(day-1);to=new Date(from)}else if(kind==='7'||kind==='30')from.setUTCDate(day-Number(kind)+1);else if(kind==='month')from.setUTCDate(1);else if(kind==='lastMonth'){from=new Date(Date.UTC(year,month-2,1,12));to=new Date(Date.UTC(year,month-1,0,12))}else if(kind==='august')from=new Date(Date.UTC(month<8?year-1:year,7,1,12));
 byId('crmStart').value=from.toISOString().slice(0,10);byId('crmEnd').value=to.toISOString().slice(0,10);
 document.querySelectorAll('[data-crm-range]').forEach(b=>{const chosen=b.dataset.crmRange===kind;b.classList.toggle('chosen',chosen);b.setAttribute('aria-pressed',String(chosen))});if(fetchRows)byId('crmApplyRange').textContent='Apply changes';
}
document.querySelectorAll('[data-crm-range]').forEach(b=>b.onclick=()=>selectRange(b.dataset.crmRange));
for(const id of ['crmStart','crmEnd'])byId(id).addEventListener('change',()=>{document.querySelectorAll('[data-crm-range]').forEach(b=>{b.classList.remove('chosen');b.setAttribute('aria-pressed','false')});byId('crmApplyRange').textContent='Apply changes'});selectRange('7',false);
appliedRange={start:byId('crmStart').value,end:byId('crmEnd').value};
byId('crmApplyRange').onclick=()=>{const start=byId('crmStart').value,end=byId('crmEnd').value;if((start&&!end)||(!start&&end)||start>end){byId('crmImportStatus').textContent='Choose a valid date range.';return}appliedRange={start,end};byId('crmApplyRange').textContent='Apply';refreshSummary()};
const reportRoutes = {sportsFlow: window.SportsFlow, enrollments: window.Enrollments, referralSpend: window.ReferralSpend};
function showReport(name) {
  for (const [key, report] of Object.entries(reportRoutes)) {
    if (key !== name) report.close();
  }
  if (!Object.hasOwn(reportRoutes, name)) return false;
  closeColumnFilter();
  reportRoutes[name].open();
  return true;
}
function select(next){
  if (Object.hasOwn(reportRoutes, next)) {
    location.hash = next;
    showReport(next);
    return;
  }
  if (Object.hasOwn(reportRoutes, location.hash.slice(1))) location.hash = next==='master'?'crmSection':'uniqueCRM';
  showReport('');
  view=next;page=1;closeColumnFilter();for(const col of Object.keys(columnFilters))if(next==='master'&&['Modified On Month','Created On Month','Location (Mapped)','Trial Modified On Month','Phone Call Task Modified On Month','Registration Task Modified On Month'].includes(col))delete columnFilters[col];updateFilterSummary();rows();
}
byId('enrollmentsTab').onclick=()=>select('enrollments');byId('sportsTab').onclick=()=>select('sportsFlow');byId('referralSpendTab').onclick=()=>select('referralSpend');byId('masterTab').onclick=()=>select('master');byId('uniqueTab').onclick=()=>select('unique');byId('crmPrev').onclick=()=>{if(page>1){page--;rows()}};byId('crmNext').onclick=()=>{if(page<pages){page++;rows()}};
function closeColumnFilter(restore=false){++filterRun;clearTimeout(filterSearchTimer);byId('crmColumnFilter').hidden=true;if(filterAnchor){filterAnchor.setAttribute('aria-expanded','false');if(restore&&filterAnchor.isConnected)filterAnchor.focus()}filterColumn='';if(savedRefreshPending){savedRefreshPending=false;rows({quiet:true})}}
function updateFilterSummary(){const names=Object.keys(columnFilters);byId('crmClear').hidden=!names.length;byId('crmActiveColumns').textContent=names.length?names.join(' · '):''}
function positionFilter(){if(!filterAnchor||byId('crmColumnFilter').hidden)return;const r=filterAnchor.getBoundingClientRect(),box=byId('crmColumnFilter');const width=Math.min(264,innerWidth-24);box.style.width=width+'px';box.style.left=Math.max(12,Math.min(r.right-width,innerWidth-width-12))+'px';box.style.top=Math.max(12,Math.min(r.bottom+6,innerHeight-box.offsetHeight-12))+'px'}
async function openColumnFilter(column,button){
 if(filterColumn===column&&!byId('crmColumnFilter').hidden){closeColumnFilter(true);return}closeColumnFilter();filterColumn=column;filterAnchor=button;button.setAttribute('aria-expanded','true');const run=++filterRun,box=byId('crmColumnFilter');box.replaceChildren();box.hidden=false;
 const title=node('h3',column);title.id='crmColumnFilterTitle';const close=node('button','×');close.type='button';close.className='crmFilterClose secondary';close.setAttribute('aria-label','Close column filter');close.onclick=()=>closeColumnFilter(true);const heading=node('div');heading.className='crmColumnFilterHeading';heading.append(title,close);box.append(heading);const loading=node('p','Loading values...');loading.setAttribute('role','status');box.append(loading);positionFilter();close.focus();
 try{
  const params=new URLSearchParams({view,column,filters:JSON.stringify(columnFilters),q:byId('query').value});const data=await request('/api/crm/filter-options?'+params);if(run!==filterRun)return;loading.remove();if(data.api_unavailable_reason){const warning=node('p',data.api_unavailable_reason);warning.className='crmMappingNotice';box.append(warning)}const rule=columnFilters[column];const error=node('p');error.className='crmColumnError';error.setAttribute('role','status');const footer=node('div');footer.className='crmColumnFilterFooter';const clear=node('button','Clear'),apply=node('button','Apply');for(const b of [clear,apply])b.type='button';clear.className='secondary';clear.onclick=()=>{delete columnFilters[column];closeColumnFilter();updateFilterSummary();page=1;rows()};
  if(data.is_date){
   const from=node('input'),through=node('input');from.type=through.type='date';from.value=rule?.from||'';through.value=rule?.through||'';for(const [label,input]of [['From',from],['Through',through]]){const field=node('label',label);field.append(input);box.append(field)}box.append(node('p','Both days included · IST'));
   apply.onclick=()=>{if(from.value&&through.value&&from.value>through.value){error.textContent='From must be before Through.';return}if(from.value||through.value)columnFilters[column]={from:from.value,through:through.value};else delete columnFilters[column];closeColumnFilter();updateFilterSummary();page=1;rows()};from.focus();
  }else{
   const search=node('input');search.type='search';search.placeholder='Search values...';search.setAttribute('aria-label',`Search ${column} values`);box.append(search);const selected=new Set(rule?.values||[]);let all=!rule;const allLabel=node('label'),allBox=node('input');allBox.type='checkbox';allBox.checked=all;allLabel.className='crmSelectAll';allLabel.append(allBox,node('span','All values (no filter)'));box.append(allLabel);const list=node('div');list.className='crmColumnValues';list.setAttribute('role','group');list.setAttribute('aria-label',column+' values');const note=node('p');box.append(list,note);let visibleValues=[],hasMore=false,searchRun=0;
   function paint(values,more){visibleValues=values;hasMore=more;list.replaceChildren();if(!values.length)list.append(node('p','No matching values'));for(const value of values){const label=node('label'),input=node('input');input.type='checkbox';input.checked=selected.has(value);input.onchange=()=>{if(all){all=false;allBox.checked=false;selected.clear()}input.checked?selected.add(value):selected.delete(value)};label.append(input,node('span',value||'(Blanks)'));list.append(label)}note.textContent=more?'First 200 values shown. Search to narrow the list.':'';positionFilter()}
   allBox.onchange=()=>{all=allBox.checked;selected.clear();paint(visibleValues,hasMore)};paint(data.values,data.has_more);
   search.oninput=()=>{clearTimeout(filterSearchTimer);const requestNumber=++searchRun;filterSearchTimer=setTimeout(async()=>{try{params.set('search',search.value);const found=await request('/api/crm/filter-options?'+params);if(filterColumn===column&&run===filterRun&&requestNumber===searchRun)paint(found.values,found.has_more)}catch(e){if(run===filterRun)error.textContent=e.message}},250)};
   apply.onclick=()=>{if(all)delete columnFilters[column];else columnFilters[column]={values:[...selected]};closeColumnFilter();updateFilterSummary();page=1;rows()};search.focus();
  }
  footer.append(clear,apply);box.append(error,footer);positionFilter();
 }catch(e){if(run===filterRun){loading.textContent='Could not load values. Close and reopen to retry.';positionFilter()}}
}
byId('crmClear').onclick=()=>{columnFilters={};closeColumnFilter();updateFilterSummary();page=1;rows()};
document.addEventListener('click',e=>{if(!byId('crmColumnFilter').contains(e.target)&&!e.target.closest('.crmHeaderFilter'))closeColumnFilter()});
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeColumnFilter(true)});window.addEventListener('resize',positionFilter);document.querySelector('.crmTableWrap').addEventListener('scroll',positionFilter);
byId('query').addEventListener('input',()=>{clearTimeout(searchTimer);closeColumnFilter();searchTimer=setTimeout(()=>{page=1;rows()},250)});
function route(){if(showReport(location.hash.slice(1)))return;if(location.hash==='#uniqueCRM'){select('unique');byId('crmSection').scrollIntoView()}else if(location.hash==='#crmSection')select('master')}
window.addEventListener('hashchange',route);route();rows();refreshSummary();
})();
