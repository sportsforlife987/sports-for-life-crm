/* Workbook/Metabase enrollments. Local database reads never start LeadSquared. */
(function(){
const $=id=>document.getElementById(id);
let sortField='Enrollment Date',sortDirection='desc';
let paidReport=null;
let active=false,page=1,pages=1,run=0,loading=false,pending=false,applied=null,filters={},editKey=null,anchor=null,column=null,filterRun=0,refreshPending=false;
function node(tag,text){const element=document.createElement(tag);if(text!==undefined)element.textContent=text;return element}
function settings(){return {start:$('enrollmentStart').value,end:$('enrollmentEnd').value,sport:$('enrollmentSport').value,centre:$('enrollmentCentre').value,q:$('enrollmentSearch').value}}
$('enrollmentColumnsToggle').onclick=()=>{
 const button=$('enrollmentColumnsToggle');
 const showAll=$('enrollmentTable').classList.toggle('showAllColumns');
 button.setAttribute('aria-pressed',String(showAll));
 button.textContent=showAll?'Show key columns':'Show all columns';
};
$('enrollmentReportsJump').onclick=()=>{
 const heading=$('enrollmentReportsTitle');
 heading.focus({preventScroll:true});
 heading.scrollIntoView({block:'start'});
};
async function request(url,options){const response=await fetch(url,options);let result;try{result=await response.json()}catch{throw Error(response.ok?'The server returned an unreadable response. Reload and retry.':'The server could not complete this request. Your saved records remain available. Retry or check the server log.')}if(!response.ok)throw Error(result.detail||'Could not load enrollments. Retry.');return result}
function display(value){if(value===null||value===undefined||value==='')return '';if(typeof value==='string'&&/^\d{4}-\d{2}-\d{2}T/.test(value)){const [date,time]=value.split('T');return date.split('-').reverse().join('-')+(time==='00:00:00'?'':' '+time)}return String(value)}
function choices(id,values,label){const selected=$(id).value;$(id).replaceChildren(new Option(label,''),...values.map(v=>new Option(v,v)));if(selected&&!values.includes(selected))$(id).add(new Option(selected,selected));$(id).value=selected}
function message(value){$('enrollmentMessage').textContent=value}
function funnel(){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),path=document.createElementNS(svg.namespaceURI,'path');svg.setAttribute('viewBox','0 0 16 16');path.setAttribute('d','M2 3h12L9.5 8.5v4l-3 1v-5Z');svg.append(path);return svg}
function closeFilter(){filterRun++;$('enrollmentColumnFilter').hidden=true;if(anchor)anchor.setAttribute('aria-expanded','false');anchor=null;column=null;if(refreshPending){refreshPending=false;load({background:true})}}
function positionFilter(){if(!anchor)return;const rect=anchor.getBoundingClientRect(),box=$('enrollmentColumnFilter'),width=Math.min(280,innerWidth-24);box.style.width=width+'px';box.style.left=Math.max(12,Math.min(rect.right-width,innerWidth-width-12))+'px';box.style.top=Math.max(12,Math.min(rect.bottom+6,innerHeight-box.offsetHeight-12))+'px'}
function filterLabel(){$('enrollmentClear').hidden=!Object.keys(filters).length;$('enrollmentActiveFilters').textContent=Object.keys(filters).join(' · ')}
async function openFilter(field,button){
 closeFilter();column=field;anchor=button;button.setAttribute('aria-expanded','true');const generation=++filterRun,box=$('enrollmentColumnFilter');box.hidden=false;box.replaceChildren();
 const heading=node('div'),title=node('h3',field),close=node('button','×');heading.className='crmColumnFilterHeading';close.type='button';close.className='secondary crmFilterClose';close.setAttribute('aria-label','Close enrollment column filter');close.onclick=closeFilter;heading.append(title,close);box.append(heading);positionFilter();close.focus();
 try{
  const params=new URLSearchParams({...applied,column:field,filters:JSON.stringify(filters)}),data=await request('/api/enrollments/filter-options?'+params);if(generation!==filterRun)return;
  const footer=node('div'),clear=node('button','Clear'),apply=node('button','Apply');footer.className='crmColumnFilterFooter';clear.type=apply.type='button';clear.className='secondary';
  clear.onclick=()=>{delete filters[field];closeFilter();filterLabel();page=1;load({background:true})};
  if(data.is_date){
   const label=node('label','Sort date'),order=node('select');order.setAttribute('aria-label','Sort '+field);
   order.append(new Option('Choose order…',''),new Option('Ascending (oldest first)','asc'),new Option('Descending (newest first)','desc'));
   order.value=sortField===field?sortDirection:'';
   order.onchange=()=>{if(!order.value)return;sortField=field;sortDirection=order.value;page=1;closeFilter();load({background:true})};
   label.append(order);box.append(label);
   const from=node('input'),through=node('input');from.type=through.type='date';from.value=filters[field]?.from||'';through.value=filters[field]?.through??indiaDay();
   for(const [text,input]of [['From',from],['Through',through]]){const label=node('label',text);label.append(input);box.append(label)}
   apply.onclick=()=>{if(from.value&&through.value&&from.value>through.value){message('From must be on or before Through.');return}if(from.value||through.value)filters[field]={from:from.value,through:through.value};else delete filters[field];closeFilter();filterLabel();page=1;load({background:true})};
  }else{
   const search=node('input');search.type='search';search.placeholder='Search values';search.setAttribute('aria-label','Search '+field+' values');box.append(search);
   const allLabel=node('label'),allBox=node('input');allBox.type='checkbox';allBox.checked=!filters[field];allLabel.className='crmSelectAll';allLabel.append(allBox,node('span','All values (no filter)'));box.append(allLabel);
   const list=node('div'),note=node('p');list.className='crmColumnValues';box.append(list,note);const selected=new Set(filters[field]?.values||[]);let valuesRun=0;
   function paint(values,more){list.replaceChildren();for(const value of values){const label=node('label'),input=node('input');input.type='checkbox';input.checked=selected.has(value);input.onchange=()=>{allBox.checked=false;input.checked?selected.add(value):selected.delete(value)};label.append(input,node('span',value||'(Blanks)'));list.append(label)}note.textContent=more?'First 200 values shown. Search to narrow the list.':!values.length?'No matching values':'';positionFilter()}
   paint(data.values,data.has_more);allBox.onchange=()=>{selected.clear();list.querySelectorAll('input').forEach(input=>input.checked=false)};
   search.oninput=async()=>{const version=++valuesRun;try{params.set('search',search.value);const found=await request('/api/enrollments/filter-options?'+params);if(generation===filterRun&&version===valuesRun)paint(found.values,found.has_more)}catch(error){message(error.message)}};
   apply.onclick=()=>{if(allBox.checked)delete filters[field];else filters[field]={values:[...selected]};closeFilter();filterLabel();page=1;load({background:true})};
  }
  footer.append(clear,apply);box.append(footer);positionFilter();
 }catch(error){if(generation===filterRun)box.append(node('p',error.message))}
}
function dailyReport(days){
 const totals=new Map();
 for(const {counts} of days)for(const [sport,count] of Object.entries(counts)){
  totals.set(sport,(totals.get(sport)||0)+count);
 }
 const sports=[...totals.keys()].sort((a,b)=>a.localeCompare(b,'en-IN'));
 const table=node('table');
 table.className='enrollmentDailyReport';
 table.createCaption().textContent='By date and sport';
 const head=table.createTHead().insertRow();
 for(const label of ['Paid At',...sports,'Grand total']){
  const cell=node('th',label);cell.scope='col';head.append(cell);
 }
 function addRow(section,label,counts,showZero){
  const row=section.insertRow(),heading=node('th',label);
  heading.scope='row';row.append(heading);
  const values=sports.map(sport=>counts.get(sport)||0);
  for(const count of values)row.append(node('td',count||showZero?count.toLocaleString('en-IN'):''));
  row.append(node('td',values.reduce((sum,count)=>sum+count,0).toLocaleString('en-IN')));
  return row;
 }
 const body=table.createTBody();
 for(const day of days)addRow(body,day.date.split('-').reverse().join('-'),new Map(Object.entries(day.counts)),false);
 addRow(table.createTFoot(),'Grand total',totals,true).className='enrollmentGrandTotal';
 return table;
}
function renderReport(){
 if(!paidReport)return;
 const {data,range}=paidReport;
 const {start,end}=range;
 const dates=start&&end?`${start} through ${end}`:start?`From ${start}`:end?`Through ${end}`:'All saved dates';
 $('enrollmentReportScope').textContent=`${dates} · Paid At, IST`;
 function row(name,count,kind=''){
  const tr=node('tr'),label=node('th',name);
  label.scope='row';tr.className=kind;
  tr.append(label,node('td',count.toLocaleString('en-IN')));
  return tr;
 }
 function table(title,group,items){
  const result=node('table'),head=result.createTHead(),header=head.insertRow(),body=result.createTBody();
  result.createCaption().textContent=title;
  for(const label of [group,'Count of Paid At']){
   const cell=node('th',label);cell.scope='col';header.append(cell);
  }
  for(const item of items){
   body.append(row(item.name,item.count,item.centres?'enrollmentSubtotal':''));
   for(const centre of item.centres||[])body.append(row(centre.name,centre.count,'enrollmentCentreRow'));
  }
  const total=items.reduce((sum,item)=>sum+item.count,0);
  result.createTFoot().append(row('Grand total',total,'enrollmentGrandTotal'));
  return result;
 }
 const select=$('enrollmentReportView');
 const headings={pivot:'Sport / Centre',sports:'Sport'};
 const report=select.value==='daily'?dailyReport(data.reports.daily):
  table(select.selectedOptions[0].textContent,headings[select.value],data.reports[select.value]);
 const result=$('enrollmentReportResult');
 result.replaceChildren(...(data.total?[report]:[node('p','No paid enrollments match these filters.'),report]));
}
$('enrollmentReportView').addEventListener('change',renderReport);
async function load({background=false}={}){
 if(!active)return;if(background&&loading){pending=true;return}if(background&&!$('enrollmentColumnFilter').hidden){refreshPending=true;return}
 if(!background)applied=settings();if(!applied)applied=settings();loading=true;const generation=++run,wrap=$('enrollmentTable').parentElement,left=wrap.scrollLeft,top=wrap.scrollTop;
 if(!background)$('enrollmentScope').textContent='Loading saved enrollments…';
 try{
  const data=await request('/api/enrollments?'+new URLSearchParams({...applied,page,sort:sortField,direction:sortDirection,filters:JSON.stringify(filters)}));if(generation!==run)return;
  if(background&&!$('enrollmentColumnFilter').hidden){refreshPending=true;return}
  page=data.page;pages=data.pages;paidReport={data,range:applied};renderReport();
  choices('enrollmentSport',data.sports,'All sports');choices('enrollmentCentre',data.centres,'All centres');
  for(const [id,values]of [['enrollmentSportList',data.sports],['enrollmentCentreList',data.centres]])$(id).replaceChildren(...values.map(value=>{const option=node('option');option.value=value;return option}));
  const head=node('tr');for(const field of data.columns){const th=node('th'),button=node('button');button.type='button';button.className='crmHeaderFilter'+(filters[field]?' isFiltered':'');button.setAttribute('aria-label','Filter enrollments '+field);button.setAttribute('aria-haspopup','dialog');button.setAttribute('aria-expanded','false');button.append(funnel());button.onclick=()=>openFilter(field,button);th.append(node('span',field+(field===sortField?(sortDirection==='asc'?' ↑':' ↓'):'')),button);head.append(th)}$('enrollmentHead').replaceChildren(head);
  const body=document.createDocumentFragment();for(const row of data.rows){const tr=node('tr');for(const field of data.columns){const cell=node('td',display(row[field]));cell.title=display(row[field]);if(field==='Player Name'&&row._manual){const edit=node('button','Edit');edit.type='button';edit.className='enrollmentEdit';edit.setAttribute('aria-label','Edit manual enrollment for '+row['Player Name']);edit.onclick=()=>manual(row);cell.append(edit)}tr.append(cell)}body.append(tr)}$('enrollmentBody').replaceChildren(body);
  $('enrollmentCount').textContent=data.total.toLocaleString();$('enrollmentIdentified').textContent=data.identified.toLocaleString();$('enrollmentManualCount').textContent=data.without_id.toLocaleString();$('enrollmentEmpty').hidden=Boolean(data.rows.length);
  $('enrollmentScope').textContent=`${data.total.toLocaleString('en-IN')} matching rows`;$('enrollmentPage').textContent=`Page ${page} of ${pages}`;$('enrollmentPrev').disabled=page<=1;$('enrollmentNext').disabled=page>=pages;
  if(background){wrap.scrollLeft=left;wrap.scrollTop=top}
 }catch(error){message(error.message);if(background)window.dispatchEvent(new CustomEvent('crm:refreshfailed'))}
 finally{if(generation===run){loading=false;if(pending){pending=false;load({background:true})}}}
}
function manual(row=null){editKey=row?row._key:null;const form=$('enrollmentManual');form.reset();form.hidden=false;$('enrollmentAdd').setAttribute('aria-expanded','true');$('enrollmentFormTitle').textContent=row?'Edit manual enrollment':'Add manual enrollment';if(row){for(const input of form.elements)if(input.name&&row[input.name]!==undefined)input.value=input.type==='date'?String(row[input.name]).slice(0,10):row[input.name]}form.querySelector('input').focus()}
function closeManual(){$('enrollmentManual').hidden=true;editKey=null;$('enrollmentAdd').setAttribute('aria-expanded','false')}
async function downloadExport(format){
 const button=$(format==='csv'?'enrollmentExportCSV':'enrollmentExportExcel');button.disabled=true;
 try{
  const response=await fetch('/api/enrollments/export?'+new URLSearchParams({...applied,filters:JSON.stringify(filters),sort:sortField,direction:sortDirection,format}));
  if(!response.ok)throw Error('Could not export enrollments. Retry.');
  const url=URL.createObjectURL(await response.blob()),link=node('a');link.href=url;link.download='enrollments.'+format;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  message('Downloaded all matching enrollment rows with the current filters and sort order.');
 }catch(error){message(error.message)}finally{button.disabled=false}
}
$('enrollmentExportCSV').onclick=()=>downloadExport('csv');$('enrollmentExportExcel').onclick=()=>downloadExport('xlsx');
$('enrollmentAdd').onclick=()=>manual();$('enrollmentCancel').onclick=closeManual;
$('enrollmentManual').onsubmit=async event=>{event.preventDefault();const form=event.currentTarget;if(!form.reportValidity())return;const value=Object.fromEntries(new FormData(form));const buttons=[...form.querySelectorAll('button')];buttons.forEach(button=>button.disabled=true);try{await request('/api/enrollments/manual'+(editKey?'/'+encodeURIComponent(editKey):''),{method:editKey?'PATCH':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value)});closeManual();message('Manual enrollment saved. Current date and column filters remain applied.');await load({background:true})}catch(error){message(error.message)}finally{buttons.forEach(button=>button.disabled=false)}};
$('enrollmentUpload').onchange=async event=>{const file=event.target.files[0];if(!file)return;event.target.disabled=true;message('Validating and importing enrollment export…');try{const result=await request('/api/enrollments/import?filename='+encodeURIComponent(file.name),{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file});message(result.already_imported?'This export was already imported. No duplicate rows added.':`${result.added} added · ${result.updated} updated · ${result.unchanged} unchanged. Manual rows preserved. Choose All saved dates to see other months.`);await load({background:true})}catch(error){message(error.message)}finally{event.target.disabled=false;event.target.value=''}};
$('enrollmentFilters').onsubmit=event=>{event.preventDefault();page=1;closeFilter();load()};
function setDateRange(){
 const preset=$('enrollmentRange').value;if(preset==='custom'){$('enrollmentStart').focus();return}
 const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
 const part=type=>Number(parts.find(p=>p.type===type).value);
 const today=new Date(Date.UTC(part('year'),part('month')-1,part('day'))),end=new Date(today),start=new Date(today);
 if(preset==='yesterday'){start.setUTCDate(start.getUTCDate()-1);end.setUTCDate(end.getUTCDate()-1)}
 else if(preset==='7'||preset==='30')start.setUTCDate(start.getUTCDate()-Number(preset)+1);
 else if(preset==='month')start.setUTCDate(1);
 else if(preset==='lastMonth'){start.setUTCDate(1);start.setUTCMonth(start.getUTCMonth()-1);end.setUTCDate(0)}
 else if(preset==='3months'){start.setUTCDate(1);start.setUTCMonth(start.getUTCMonth()-2)}
 else if(preset==='year'){start.setUTCMonth(0,1)}
 $('enrollmentStart').value=['all','throughToday'].includes(preset)?'':start.toISOString().slice(0,10);
 $('enrollmentEnd').value=preset==='all'?'':end.toISOString().slice(0,10);
 page=1;closeFilter();load();
}
$('enrollmentRange').onchange=setDateRange;
for(const id of ['enrollmentStart','enrollmentEnd'])$(id).oninput=()=>{$('enrollmentRange').value='custom'};
$('enrollmentPrev').onclick=()=>{if(page>1){page--;load({background:true})}};$('enrollmentNext').onclick=()=>{if(page<pages){page++;load({background:true})}};
$('enrollmentClear').onclick=()=>{filters={};filterLabel();closeFilter();page=1;load({background:true})};
window.addEventListener('crm:datachanged',()=>{if(active)load({background:true})});window.addEventListener('resize',positionFilter);$('enrollmentTable').parentElement.addEventListener('scroll',positionFilter);
document.addEventListener('click',event=>{if(!$('enrollmentColumnFilter').contains(event.target)&&!event.target.closest('.crmHeaderFilter'))closeFilter()});document.addEventListener('keydown',event=>{if(event.key==='Escape')closeFilter()});
window.Enrollments={open(){if(active)return;active=true;document.body.classList.add('enrollmentsView');$('enrollmentsSection').hidden=false;for(const id of ['masterTab','uniqueTab','sportsTab'])$(id).setAttribute('aria-pressed','false');$('enrollmentsTab').setAttribute('aria-pressed','true');window.scrollTo({top:0});if($('enrollmentRange').value==='throughToday')setDateRange();else load()},close(){active=false;run++;loading=false;pending=false;refreshPending=false;closeFilter();document.body.classList.remove('enrollmentsView');$('enrollmentsSection').hidden=true;$('enrollmentsTab').setAttribute('aria-pressed','false')}};
})();
