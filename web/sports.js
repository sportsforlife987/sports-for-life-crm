/* Sports Flow is a read-only pivot over the complete stored Unique Leads set. */
(function(){
const $=id=>document.getElementById(id), expanded=new Set();let active=false, data=null, generation=0, timer=null, loading=false, pendingReload=false, savedTimer=null;
const names={overview:'Sports overview',leads:'Leads created',calls:'Phone call outcomes',interest:'Connected outcomes',trials:'Trial status',registrations:'Registration status',won:'Won leads'};
function node(tag,text){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e}
function options(id,values,label){const select=$(id),chosen=select.value;select.replaceChildren(new Option(label,''),...values.map(v=>new Option(v,v)));if(chosen&&!values.includes(chosen))select.add(new Option(chosen+' (no matches)',chosen));select.value=chosen}
function month(v){if(v==='Undated')return v;const [y,m]=v.split('-').map(Number);return new Intl.DateTimeFormat('en-IN',{month:'short',year:'numeric',timeZone:'UTC'}).format(new Date(Date.UTC(y,m-1,1)))}
function settings(){return {centre_basis:$('flowCentreBasis').value,report:$('flowReport').value,layout:$('flowLayout').value,basis:$('flowBasis').value,source:$('flowSource').value,sport:$('flowSport').value,centre:$('flowCentre').value,start:$('flowStart').value,end:$('flowEnd').value,trial_done_only:$('flowReport').value==='registrations'&&$('flowTrialOnly').checked}}
let saved=[],selectedId=null,savedRequestVersion=0;
async function savedRequest(url,options){const response=await fetch(url,options);const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Could not save reports. Try again.');return result}
function panel(id,open){$(id).hidden=!open;$(id==='flowSavedPanel'?'flowSavedToggle':'flowSaveToggle').setAttribute('aria-expanded',String(open))}
function renderSaved(){
const basis=$('flowBasis').value, label=basis==='created'?'Created On':'Modified On';
const matching=saved.filter(report=>report.settings.basis===basis && (basis==='created' || report.settings.report==='calls' || (Object.values(modifiedDetailReports).includes(report.settings.report) && report.settings.layout==='status')));
const list=$('flowSavedList');
list.replaceChildren();
$('flowSavedTitle').textContent=`Saved reports · ${label}`;
$('flowSavedToggle').textContent=`Saved reports (${matching.length})`;
if(!matching.length){list.append(node('p',`No saved reports for ${label}.`));return}
for(const report of matching){const row=node('div');row.className='flowSavedRow';const info=node('div');const open=node('button',report.name);open.type='button';open.className='flowSavedOpen secondary';open.onclick=()=>openSaved(report);const s=report.settings;info.append(open,node('p',`${names[s.report]} · ${s.basis==='created'?'Created On':'Modified On'} · ${s.sport||'All sports'} · ${s.centre||'All centres'} · ${s.start||'Earliest'} to ${s.end||'Latest'}`));const remove=node('button','Delete');remove.type='button';remove.className='secondary';remove.setAttribute('aria-label',`Delete saved report ${report.name}`);remove.onclick=async()=>{if(!confirm(`Delete saved report “${report.name}”?`))return;remove.disabled=true;try{await savedRequest('/api/crm/sports-reports/'+report.id,{method:'DELETE'});if(selectedId===report.id){selectedId=null;$('flowSaveUpdate').hidden=true}await refreshSaved();$('flowSavedMessage').textContent='Saved report deleted.'}catch(e){$('flowSavedMessage').textContent=e.message;remove.disabled=false}};const actions=node('div');actions.className='flowSavedActions';const edit=node('button','Edit');edit.type='button';edit.className='secondary';edit.dataset.reportEdit=report.id;edit.setAttribute('aria-label',`Edit name of saved report ${report.name}`);edit.onclick=()=>editSavedName(report,info,actions,open);actions.append(edit,remove);row.append(info,actions);list.append(row)}}
function focusSavedEdit(id){[...document.querySelectorAll('[data-report-edit]')].find(b=>b.dataset.reportEdit===id)?.focus()}
function editSavedName(report,info,actions,open){
if(info.querySelector('form'))return;
const form=node('form');form.className='flowSavedRename';
const label=node('label','Report name'),input=node('input');input.id='rename-'+report.id;input.name='name';input.value=report.name;input.required=true;input.maxLength=100;label.htmlFor=input.id;
const buttons=node('div'),save=node('button','Save name'),cancel=node('button','Cancel');buttons.className='flowSavedActions';save.type='submit';cancel.type='button';cancel.className='secondary';
const error=node('p');error.className='flowSavedError';error.setAttribute('role','alert');
cancel.onclick=()=>{renderSaved();focusSavedEdit(report.id)};
form.onkeydown=e=>{if(e.key==='Escape'&&!save.disabled){e.preventDefault();cancel.click()}};
form.onsubmit=async e=>{e.preventDefault();if(!form.reportValidity())return;save.disabled=cancel.disabled=input.disabled=true;error.textContent='';save.textContent='Saving…';
try{const updated=await savedRequest('/api/crm/sports-reports/'+report.id,{method:'PATCH',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:input.value})});if(selectedId===report.id)$('flowSaveName').value=updated.name;await refreshSaved();focusSavedEdit(report.id);$('flowSavedMessage').textContent=`Renamed to “${updated.name}”. Saved filters are unchanged.`}
catch(e){error.textContent=e.message;save.disabled=cancel.disabled=input.disabled=false;save.textContent='Save name';input.focus()}};
buttons.append(save,cancel);form.append(label,input,buttons,error);open.hidden=true;actions.hidden=true;info.prepend(form);input.focus();input.select();
}
async function refreshSaved(){const run=++savedRequestVersion;const result=await savedRequest('/api/crm/sports-reports');if(run!==savedRequestVersion)return;saved=result.reports;renderSaved()}
function openSaved(report){selectedId=report.id;
const savedSettings = report.settings;
reportView.value = savedSettings.report === 'leads' && savedSettings.source === 'leadsquared'
  ? (Object.keys(summaryLayout).find(view => summaryLayout[view] === savedSettings.layout) || '')
  : '';
if (savedSettings.layout === 'status' && savedSettings.source === 'api' && savedSettings.centre_basis === 'raw' &&
    (savedSettings.report !== 'registrations' || savedSettings.trial_done_only)) {
  reportView.value = Object.keys(outcomeReports).find(view => outcomeReports[view] === savedSettings.report) || reportView.value;
}
if (savedSettings.basis === 'modified' && savedSettings.report === 'calls' && savedSettings.layout === 'status') {
  reportView.value = 'phone-by-centre';
}
if (savedSettings.basis === 'modified' && savedSettings.report === 'registrations' && savedSettings.layout === 'status' && !savedSettings.trial_done_only) {
  reportView.value = 'registration-by-centre';
}
const ids={centre_basis:'flowCentreBasis',report:'flowReport',layout:'flowLayout',basis:'flowBasis',source:'flowSource',sport:'flowSport',centre:'flowCentre',start:'flowStart',end:'flowEnd'};for(const [key,id]of Object.entries(ids)){const input=$(id),value=report.settings[key]??(key==='centre_basis'?'raw':'');if(input.tagName==='SELECT'&&![...input.options].some(o=>o.value===value))input.add(new Option(value,value));input.value=value} showDateView(report.settings.basis);$('flowTrialOnly').checked=report.settings.trial_done_only;expanded.clear();for(const name of report.expanded)expanded.add(name);$('flowSaveName').value=report.name;$('flowSaveUpdate').hidden=false;$('flowSavedMessage').textContent=`Opened “${report.name}”. Showing current synced values.`;panel('flowSaveForm',false);load()}
async function saveCurrent(update){if(!$('flowSaveForm').reportValidity())return;const buttons=[$('flowSaveNew'),$('flowSaveUpdate')];buttons.forEach(b=>b.disabled=true);try{if(!data)throw Error('Apply filters and wait for the report before saving.');const report=await savedRequest('/api/crm/sports-reports'+(update?'/'+selectedId:''),{method:update?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:$('flowSaveName').value,settings:data.filters,expanded:[...expanded]})});selectedId=report.id;$('flowSaveUpdate').hidden=false;await refreshSaved();panel('flowSaveForm',false);panel('flowSavedPanel',true);$('flowSavedMessage').textContent=`“${report.name}” saved. Its values use the latest synced data.`}catch(e){$('flowSavedMessage').textContent=e.message}finally{buttons.forEach(b=>b.disabled=false)}}
async function exportReport(format){
if(!data)return;
const buttons=[$('flowExportExcel'),$('flowExportCsv')];buttons.forEach(b=>b.disabled=true);
$('flowSavedMessage').textContent='Preparing download…';
try{const response=await fetch('/api/crm/sports-flow/export?'+new URLSearchParams({...data.filters,format}));if(!response.ok){const error=await response.json();throw Error(error.detail||'Export failed. Try again.')}const blob=await response.blob(),url=URL.createObjectURL(blob),link=node('a');link.href=url;link.download=response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||`sports-flow.${format}`;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);$('flowSavedMessage').textContent='Report downloaded with all matching centres and totals.'}catch(error){$('flowSavedMessage').textContent=error.message}finally{buttons.forEach(b=>b.disabled=false)}
}
$('flowExportExcel').onclick=()=>exportReport('xlsx');$('flowExportCsv').onclick=()=>exportReport('csv');
$('flowSavedToggle').onclick=async()=>{panel('flowSavedPanel',$('flowSavedPanel').hidden);try{await refreshSaved()}catch(e){$('flowSavedMessage').textContent=e.message}};
$('flowSaveToggle').onclick=()=>{panel('flowSaveForm',$('flowSaveForm').hidden);if(!$('flowSaveForm').hidden)$('flowSaveName').focus()};
$('flowSaveCancel').onclick=()=>panel('flowSaveForm',false);$('flowSaveForm').onsubmit=e=>{e.preventDefault();saveCurrent(false)};$('flowSaveUpdate').onclick=()=>saveCurrent(true);
refreshSaved().catch(e=>{$('flowSavedMessage').textContent=e.message});
const dateChoices = [$('flowViewCreated'), $('flowViewModified')];
const reportView = $('flowReportView');
const summaryLayout = {'by-month': 'month', 'by-centre': 'status'};
const outcomeReports = {'phone-outcomes': 'calls', 'phone-by-centre': 'calls', 'connected-outcomes': 'interest', 'trial-outcomes': 'trials', 'registration-after-trial': 'registrations', 'registration-by-centre': 'registrations', 'won-leads': 'won'};
const modifiedDetailReports = {'phone-by-centre': 'calls', 'connected-outcomes': 'interest', 'trial-outcomes': 'trials', 'registration-by-centre': 'registrations'};
reportView.onchange = () => {
  const outcomeReport = outcomeReports[reportView.value];
  $('flowReport').value = outcomeReport || 'leads';
  $('flowLayout').value = outcomeReport ? 'status' : summaryLayout[reportView.value];
  $('flowSource').value = outcomeReport ? 'api' : 'leadsquared';
  $('flowCentreBasis').value = 'raw';
  $('flowTrialOnly').checked = reportView.value === 'registration-after-trial';
  selectedId = null;
  $('flowSaveUpdate').hidden = true;
  expanded.clear();
  load();
};
const filterDrawer = $('flowFilterDrawer');
$('flowOpenFilters').onclick = () => filterDrawer.showModal();
$('flowCloseFilters').onclick = () => filterDrawer.close();

const dateFrom = $('flowDateFrom');
const dateThrough = $('flowDateThrough');
const datePreset = $('flowDatePreset');

function syncDateInputs() {
  datePreset.value = 'custom';
  dateFrom.value = $('flowStart').value;
  dateThrough.value = $('flowEnd').value;
  dateThrough.setCustomValidity('');
}

function resetDates() {
  $('flowStart').value = '2026-04-01';
  $('flowEnd').value = indiaDay();
  syncDateInputs();
}

function applyDates() {
  expanded.clear();
  load();
}

function presetDates(preset) {
  if (preset === 'all') return ['', ''];
  const [year, month, day] = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date()).split('-').map(Number);
  const date = (monthOffset, dayOfMonth) => new Date(Date.UTC(year, month - 1 + monthOffset, dayOfMonth))
    .toISOString().slice(0, 10);
  switch (preset) {
    case 'today': return [date(0, day), date(0, day)];
    case 'yesterday': return [date(0, day - 1), date(0, day - 1)];
    case '7': return [date(0, day - 6), date(0, day)];
    case '30': return [date(0, day - 29), date(0, day)];
    case 'month': return [date(0, 1), date(0, day)];
    case 'last-month': return [date(-1, 1), date(0, 0)];
    case '3-months': {
      const lastDay = new Date(Date.UTC(year, month - 3, 0)).getUTCDate();
      return [date(-3, Math.min(day, lastDay)), date(0, day)];
    }
  }
}

datePreset.onchange = () => {
  if (datePreset.value === 'custom') return;
  [dateFrom.value, dateThrough.value] = presetDates(datePreset.value);
  dateThrough.setCustomValidity('');
  $('flowDateFilter').requestSubmit();
};

for (const input of [dateFrom, dateThrough]) {
  input.oninput = () => {
    datePreset.value = 'custom';
    dateThrough.setCustomValidity('');
  };
}
$('flowDateFilter').onsubmit = event => {
  event.preventDefault();
  if (dateFrom.value && dateThrough.value && dateFrom.value > dateThrough.value) {
    dateThrough.setCustomValidity('Through must be on or after From.');
    dateThrough.reportValidity();
    return;
  }
  $('flowStart').value = dateFrom.value;
  $('flowEnd').value = dateThrough.value;
  applyDates();
};
$('flowResetDates').onclick = () => {
  resetDates();
  applyDates();
};

function paintCreatedCentres(result) {
  const table = $('flowCreatedCentresTable');
  const toggleAll = $('flowCreatedCentresExpand');
  const focusedSport = document.activeElement?.dataset.createdSport;
  const groups = [];
  const body = document.createDocumentFragment();

  function countRow(name, count) {
    const row = node('tr');
    const heading = node('th', name);
    heading.scope = 'row';
    row.append(heading, node('td', count.toLocaleString('en-IN')));
    return row;
  }

  function updateToggle() {
    const allExpanded = groups.every(group => expanded.has(group.name));
    toggleAll.textContent = allExpanded ? 'Collapse all centres' : 'Expand all centres';
  }

  for (const sport of result.rows) {
    const subtotal = countRow('', sport.total);
    subtotal.className = 'flowSportRow';
    const button = node('button');
    button.type = 'button';
    button.className = 'flowSportButton';
    button.dataset.createdSport = sport.name;
    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const arrow = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    icon.setAttribute('aria-hidden', 'true');
    arrow.setAttribute('href', '#arrow');
    icon.append(arrow);
    button.append(icon, node('span', sport.name));
    subtotal.firstElementChild.append(button);
    const centres = sport.centres.map(centre => {
      const row = countRow(centre.name, centre.total);
      row.className = 'flowCentreRow';
      return row;
    });

    function setExpanded(open) {
      if (open) expanded.add(sport.name);
      else expanded.delete(sport.name);
      button.setAttribute('aria-expanded', String(open));
      for (const row of centres) row.hidden = !open;
    }

    setExpanded(expanded.has(sport.name));
    button.onclick = () => {
      setExpanded(!expanded.has(sport.name));
      updateToggle();
    };
    groups.push({name: sport.name, button, setExpanded});
    body.append(subtotal, ...centres);
  }
  toggleAll.onclick = () => {
    const open = groups.some(group => !expanded.has(group.name));
    for (const group of groups) group.setExpanded(open);
    updateToggle();
  };
  updateToggle();
  table.tBodies[0].replaceChildren(body);
  table.tFoot.replaceChildren(countRow('Grand total', result.totals.total));
  groups.find(group => group.name === focusedSport)?.button.focus({preventScroll: true});
}

function paintMonthlyBreakdown(section, breakdown) {
  section.hidden = !breakdown?.rows.length;
  if (section.hidden) return;
  const table = section.querySelector('table');
  const monthHeaders = node('tr');
  const outcomeHeaders = node('tr');
  const sport = node('th', 'Sports');
  sport.scope = 'col';
  sport.rowSpan = 2;
  monthHeaders.append(sport);
  for (const key of breakdown.months) {
    const heading = node('th', month(key));
    heading.colSpan = breakdown.outcomes.length;
    heading.scope = 'colgroup';
    monthHeaders.append(heading);
    for (const outcome of breakdown.outcomes) {
      const column = node('th', outcome);
      column.scope = 'col';
      outcomeHeaders.append(column);
    }
    const subtotal = node('th', 'Total');
    subtotal.scope = 'col';
    subtotal.rowSpan = 2;
    subtotal.className = 'flowMonthTotal';
    subtotal.setAttribute('aria-label', month(key) + ' total');
    monthHeaders.append(subtotal);
  }
  const grandTotal = node('th', 'Grand total');
  grandTotal.scope = 'col';
  grandTotal.rowSpan = 2;
  monthHeaders.append(grandTotal);
  function outcomeRow(item) {
    const row = node('tr');
    const heading = node('th', item.name);
    heading.scope = 'row';
    row.append(heading);
    for (const counts of item.values) {
      for (const count of counts) row.append(node('td', count.toLocaleString('en-IN')));
      const subtotal = node('td', counts.reduce((sum, count) => sum + count, 0).toLocaleString('en-IN'));
      subtotal.className = 'flowMonthTotal';
      row.append(subtotal);
    }
    row.append(node('td', item.total.toLocaleString('en-IN')));
    return row;
  }
  for (const group of table.querySelectorAll('colgroup')) group.remove();
  const groups = [1, ...breakdown.months.flatMap(() => [breakdown.outcomes.length, 1]), 1];
  for (const span of groups) {
    const group = node('colgroup');
    group.span = span;
    table.tHead.before(group);
  }
  table.tHead.replaceChildren(monthHeaders, outcomeHeaders);
  table.tBodies[0].replaceChildren(...breakdown.rows.map(outcomeRow));
  table.tFoot.replaceChildren(outcomeRow(breakdown.totals));
}

function paintLeadSummary(result, view) {
  const status = $('flowCreatedSummaryStatus');
  const wrap = $('flowCreatedSummaryWrap');
  const centreReport = $('flowCreatedCentres');
  const {start, end, basis} = result.filters;
  const byMonth = view === 'by-month';
  const total = $('flowCreatedLeadTotal');
  total.querySelector('strong').textContent = result.report_count.toLocaleString('en-IN');
  total.hidden = !result.report_count;
  paintMonthlyBreakdown($('flowMonthlyOutcomes'), byMonth ? result.monthly_outcomes : null);
  paintMonthlyBreakdown($('flowMonthlyConnected'), byMonth ? result.monthly_connected : null);
  paintMonthlyBreakdown($('flowMonthlyTrials'), byMonth ? result.monthly_trials : null);
  paintMonthlyBreakdown($('flowMonthlyRegistrations'), byMonth ? result.monthly_registrations : null);
  const dateVerb = basis === 'created' ? 'Created' : 'Modified';
  $('flowCreatedSummaryTitle').textContent = `Leads ${dateVerb} by ${byMonth ? 'Month' : 'Sport and Centre'}`;
  showSyncDate('flowCreatedSummaryTitle', result.completed_at);
  if (byMonth) {
    const {phone_completed_at, trial_completed_at, registration_completed_at} = result.mapping_watermarks;
    showSyncDate('flowMonthlyOutcomesTitle', phone_completed_at);
    showSyncDate('flowMonthlyConnectedTitle', phone_completed_at);
    showSyncDate('flowMonthlyTrialsTitle', trial_completed_at);
    showSyncDate('flowMonthlyRegistrationsTitle', earliestSync(trial_completed_at, registration_completed_at));
  }
  const range = start && start === end ? start : `${start || 'Earliest available'} to ${end || 'latest available'}`;
  $('flowCreatedSummaryScope').textContent = `LeadSquared Sport field${byMonth ? '' : ' · Mapped centres'} · ${range} · ${result.date_label} in IST`;
  wrap.hidden = !byMonth || !result.rows.length;
  centreReport.hidden = byMonth || !result.rows.length;
  status.textContent = result.rows.length ? '' : 'No leads match these filters.';
  if (result.rows.length && byMonth) {
    const table = $('flowCreatedSummaryTable');
    const headings = node('tr');
    const months = result.columns.map(({key}) => {
      if (key === 'Undated') return key;
      const [year, number] = key.split('-');
      return `${year} - M${number} (${month(key).split(' ')[0]} ${year.slice(-2)})`;
    });
    for (const text of ['Sport', ...months, 'Grand Total']) {
      const th = node('th', text);
      th.scope = 'col';
      headings.append(th);
    }
    function summaryRow(row) {
      const tr = node('tr');
      const th = node('th', row.name);
      th.scope = 'row';
      tr.append(th);
      for (const value of row.values) tr.append(node('td', value ? value.toLocaleString() : ''));
      tr.append(node('td', row.total.toLocaleString()));
      return tr;
    }
    table.tHead.replaceChildren(headings);
    table.tBodies[0].replaceChildren(...result.rows.map(summaryRow));
    table.tFoot.replaceChildren(summaryRow(result.totals));
  } else if (result.rows.length) {
    paintCreatedCentres(result);
  }
}

$('flowBack').onclick = () => {
  const previous = dateChoices.find(button => button.dataset.basis === $('flowBasis').value);
  ++generation;
  clearTimeout(timer);
  loading = false;
  pendingReload = false;
  data = null;
  $('flowReportContent').removeAttribute('aria-busy');
  showDateView(null);
  previous?.focus();
};
function showDateView(basis) {
  $('flowBasis').value = basis || 'created';
  syncDateInputs();
  const modified = basis === 'modified';
  for (const option of reportView.options) {
    if (!option.value) continue;
    option.hidden = modified ? option.value !== 'phone-outcomes' && !modifiedDetailReports[option.value] : ['phone-by-centre', 'registration-by-centre'].includes(option.value);
    option.disabled = option.hidden;
    if (option.value === 'connected-outcomes') {
      option.textContent = modified ? 'Connected outcomes by sport and centre' : 'Connected outcomes';
    }
    if (option.value === 'trial-outcomes') {
      option.textContent = modified ? 'Trial status by sport and centre' : 'Trial outcomes';
    }
  }
  if (modified && reportView.selectedOptions[0]?.disabled) reportView.value = 'phone-outcomes';
  $('flowDateHint').textContent = modified
    ? 'Dates use each activity’s date, or the lead’s Modified On date when the activity date is blank. Both dates are inclusive in IST.'
    : 'Presets apply immediately. Use Apply dates for a custom range. Dates are inclusive and in IST.';
  $('flowOpenFilters').hidden = modified;
  renderSaved();
  $('flowReportContent').hidden = !basis;
  $('flowDateChoices').hidden = Boolean(basis);
  $('flowIntro').hidden = Boolean(basis);
  $('flowViewLabel').textContent = basis === 'modified' ? 'Modified On' : 'Created On';
  if (!basis && filterDrawer.open) filterDrawer.close();
  $('flowReportActions').hidden = !basis;
  for (const button of dateChoices) {
    button.setAttribute('aria-pressed', String(button.dataset.basis === basis));
  }
}
for (const button of dateChoices) {
  button.onclick = () => {
    if (button.getAttribute('aria-pressed') === 'true') return;
    data = null;
    expanded.clear();
    $('flowTable').hidden = true;
    $('flowEmpty').hidden = true;
    $('flowExpand').disabled = true;
    $('flowScope').textContent = '';
    for (const id of ['flowLeads', 'flowConnected', 'flowTrials', 'flowRegistered']) $(id).textContent = '—';
    selectedId = null;
    $('flowSaveUpdate').hidden = true;
    $('flowSavedMessage').textContent = '';
    panel('flowSavedPanel', false);
    panel('flowSaveForm', false);
    const modified = button.dataset.basis === 'modified';
    reportView.value = modified ? 'phone-outcomes' : 'by-month';
    $('flowReport').value = modified ? 'calls' : 'leads';
    $('flowLayout').value = modified ? 'month_status' : 'month';
    $('flowSource').value = modified ? 'api' : 'leadsquared';
    resetDates();
    showDateView(button.dataset.basis);
    $('flowBack').focus();
    load();
  };
}
function controls(){
  const createdLeads = $('flowBasis').value === 'created' && $('flowReport').value === 'leads';
  const summary = Boolean(summaryLayout[reportView.value]);
  const available = {workbook: createdLeads, leadsquared: $('flowReport').value === 'leads'};
  for (const [source, allowed] of Object.entries(available)) {
    $('flowSource').querySelector(`[value="${source}"]`).disabled = !allowed;
    if (!allowed && $('flowSource').value === source) $('flowSource').value = 'all';
  }
  const workbook = $('flowSource').value === 'workbook';
  for (const id of ['flowSource', 'flowLayout', 'flowCentreBasis']) {
    $(id).closest('label').hidden = summary || reportView.value === 'won-leads' || (id === 'flowLayout' && Boolean(outcomeReports[reportView.value])) ||
      (id === 'flowCentreBasis' && $('flowBasis').value === 'modified');
  }
  $('flowCentreBasis').disabled = workbook || summary;
  if (workbook) $('flowCentreBasis').value = 'mapped';
  const overview=$('flowReport').value==='overview';$('flowLayout').querySelector('[value="month_status"]').disabled=overview;if(overview&&$('flowLayout').value==='month_status')$('flowLayout').value='month';$('flowTrialFilter').hidden=$('flowReport').value!=='registrations'||reportView.value==='registration-after-trial'}
function paint(){if(!data)return;const totalColumn=!(['overview','leads'].includes(data.filters.report)&&data.filters.layout==='status');const grouped=data.columns.some(c=>c.group);const head=node('tr'),label=node('th',data.filters.basis==='modified'?'Sports / Location (Mapped)':'Sport / centre');label.scope='col';head.append(label);const sub=node('tr');if(grouped){label.rowSpan=2;for(const group of [...new Set(data.columns.map(c=>c.group))]){const th=node('th',month(group));th.colSpan=data.columns.filter(c=>c.group===group).length;th.scope='colgroup';head.append(th)}for(const col of data.columns){const th=node('th',col.label);th.scope='col';sub.append(th)}}else{for(const col of data.columns){const th=node('th',data.filters.layout==='month'?month(col.label):col.label);th.scope='col';head.append(th)}}if(totalColumn){const th=node('th','Grand total');th.scope='col';if(grouped)th.rowSpan=2;head.append(th)}const basisRow = node('tr');
const basisLabel = node('th', data.date_label + (data.filters.layout !== 'status' ? ' Month' : ''));
basisLabel.className = 'flowDateBand';
basisLabel.dataset.basis = data.filters.basis;
basisLabel.colSpan = data.columns.length + 1 + Number(totalColumn);
basisRow.append(basisLabel);
$('flowHead').replaceChildren(basisRow, head, ...(grouped ? [sub] : []));
const body=document.createDocumentFragment();function values(tr,row){for(const n of row.values){const td=node('td',n.toLocaleString());if(n===0)td.className='flowZero';tr.append(td)}if(totalColumn)tr.append(node('td',row.total.toLocaleString()))}
for(const sport of data.rows){const tr=node('tr');tr.className='flowSportRow';const th=node('th');th.scope='row';const button=node('button');button.type='button';button.className='flowSportButton';button.setAttribute('aria-expanded',String(expanded.has(sport.name)));button.setAttribute('aria-label',`${expanded.has(sport.name)?'Collapse':'Expand'} ${sport.name} centres`);const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),use=document.createElementNS('http://www.w3.org/2000/svg','use');use.setAttribute('href','#arrow');svg.setAttribute('aria-hidden','true');svg.append(use);button.append(svg,node('span',sport.name),node('small',`${sport.centres.length} centres`));button.onclick=()=>{expanded.has(sport.name)?expanded.delete(sport.name):expanded.add(sport.name);paint();const replacement=[...document.querySelectorAll('.flowSportButton')].find(b=>b.querySelector('span').textContent===sport.name);replacement?.focus()};th.append(button);tr.append(th);values(tr,sport);body.append(tr);if(expanded.has(sport.name)){for(const centre of sport.centres){const row=node('tr');row.className='flowCentreRow';const title=node('th',centre.name);title.scope='row';row.append(title);values(row,centre);body.append(row)}}}
$('flowBody').replaceChildren(body);const foot=node('tr');foot.append(node('th','Grand total'));values(foot,data.totals);$('flowFoot').replaceChildren(foot);$('flowExpand').textContent=data.rows.length&&data.rows.every(r=>expanded.has(r.name))?'Collapse all centres':'Expand all centres';$('flowExpand').disabled=data.rows.length===0;
}
const modifiedActivityReports = [
  {kind: 'trial', report: 'trials', table: 'flowMonthlyTrialStatus', status: 'flowModifiedTrialStatus', title: 'flowModifiedTrialTitle'},
  {kind: 'registration', report: 'registrations', table: 'flowMonthlyRegistrationStatus', status: 'flowModifiedRegistrationStatus', title: 'flowModifiedRegistrationTitle'},
];
const syncDateFormat = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit',
});
function earliestSync(...stamps){
  return stamps.every(Boolean) ? stamps.reduce((oldest, stamp) => new Date(stamp) < new Date(oldest) ? stamp : oldest) : null;
}
function showSyncDate(title, stamp){
  const heading = $(title);
  heading.querySelector('.flowSyncDate')?.remove();
  const date = stamp ? new Date(stamp) : null;
  const time = date && !Number.isNaN(date.getTime());
  const label = node(time ? 'time' : 'span', time ? `Synced through ${syncDateFormat.format(date)} IST` : 'No completed sync recorded');
  label.className = 'flowSyncDate';
  if (time) label.dateTime = stamp;
  heading.append(label);
}

async function load({background = false} = {}) {
  const content = $('flowReportContent');
  if (!active || content.hidden) return;
  if (background && loading) { pendingReload = true; return; }
  const view = reportView.value;
  const modified = $('flowBasis').value === 'modified';
  const modifiedDetail = modified ? modifiedDetailReports[view] : undefined;
  const monthlyModified = modified && !modifiedDetail;
  const layout = summaryLayout[view];
  const summary = $('flowCreatedSummary');
  const detailed = $('flowDetailedReport');
  const status = $(monthlyModified ? 'flowModifiedStatus' : layout ? 'flowCreatedSummaryStatus' : 'flowStatus');
  const wrap = monthlyModified ? $('flowMonthlyPhone').querySelector('.flowTableWrap') : layout
    ? (view === 'by-month' ? $('flowCreatedSummaryWrap') : $('flowCreatedCentresTable').parentElement)
    : $('flowTable').parentElement;
  const {scrollLeft, scrollTop} = wrap;
  $('flowModifiedReport').hidden = !monthlyModified;
  summary.hidden = modified || !layout;
  detailed.hidden = monthlyModified || Boolean(layout);
  if (!background) {
    data = null;
    controls();
    status.textContent = 'Loading matching leads…';
    if (monthlyModified) {
      $('flowMonthlyPhone').hidden = true;
      $('flowMonthlyPhoneConnected').hidden = true;
      for (const report of modifiedActivityReports) {
        $(report.table).hidden = true;
        $(report.status).textContent = 'Loading matching ' + report.report + '…';
      }
    } else if (layout) {
      $('flowCreatedLeadTotal').hidden = true;
      $('flowCreatedSummaryTitle').textContent = reportView.selectedOptions[0].textContent;
      $('flowCreatedSummaryScope').textContent = '';
      $('flowCreatedSummaryWrap').hidden = true;
      $('flowMonthlyOutcomes').hidden = true;
      $('flowMonthlyConnected').hidden = true;
      $('flowMonthlyTrials').hidden = true;
      $('flowMonthlyRegistrations').hidden = true;
      $('flowCreatedCentres').hidden = true;
    } else {
      $('flowTable').hidden = true;
      $('flowEmpty').hidden = true;
      $('flowScope').textContent = '';
      $('flowReportTitle').textContent = names[$('flowReport').value];
      $('flowExpand').disabled = true;
      for (const id of ['flowLeads','flowConnected','flowTrials','flowRegistered']) $(id).textContent = '—';
    }
  }
  const params = background && data ? {...data.filters} : settings();
  if (layout) Object.assign(params, {
    report: 'leads', layout, source: 'leadsquared', centre_basis: view === 'by-centre' ? 'mapped' : 'raw',
  });
  if (outcomeReports[view]) Object.assign(params, {report: outcomeReports[view], layout: 'status'});
  if (view === 'registration-after-trial') params.trial_done_only = true;
  if (view === 'won-leads') Object.assign(params, {source: 'api', centre_basis: 'raw'});
  if (modified) Object.assign(params, {
    report: modifiedDetail || 'calls', layout: modifiedDetail ? 'status' : 'month_status', source: 'api', centre_basis: 'raw', sport: '', centre: '', trial_done_only: false,
  });
  document.querySelector('#flowDetailedReport .flowSummary').hidden = params.report === 'won';
  loading = true;
  clearTimeout(timer);
  const run = ++generation;
  for (const id of ['flowExportExcel','flowExportCsv','flowSaveToggle','flowRefresh']) $(id).disabled = true;
  content.setAttribute('aria-busy', 'true');
  try {
    const fetchReport = async filters => {
      const url = '/api/crm/sports-flow?' + new URLSearchParams(filters);
      let response = await fetch(url);
      if (response.status >= 500) {
        await new Promise(resolve => setTimeout(resolve, 750));
        if (run !== generation) return null;
        response = await fetch(url);
      }
      const result = await response.json().catch(() => null);
      if (!response.ok || !result) {
        throw Error(typeof result?.detail === 'string' ? result.detail : 'The report could not be loaded. Use Refresh report to retry.');
      }
      return result;
    };
    const result = await fetchReport(params);
    if (run !== generation) return;
    data = result;
    options('flowSport', data.sports, 'All sports');
    options('flowCentre', data.centres, 'All centres');
    if (monthlyModified) {
      paintMonthlyBreakdown($('flowMonthlyPhone'), result.monthly_phone_outcomes);
      paintMonthlyBreakdown($('flowMonthlyPhoneConnected'), result.monthly_phone_connected);
      for (const title of ['flowModifiedTitle', 'flowModifiedConnectedTitle']) {
        showSyncDate(title, result.mapping_watermarks.phone_completed_at);
      }
      const reportDates = result.mapping_watermarks.activity_dates_completed_at;
      const dateImport = reportDates
        ? ' Activity dates last synced: ' + new Date(reportDates).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata'}) + ' IST.'
        : '';
      const backfill = result.activity_backfill_pages || {};
      const pendingSources = [['activity_dates', 'Activity dates'], ['opportunity', 'Won/Lost statuses']]
        .filter(([key]) => key in backfill).map(([, label]) => label);
      const pending = pendingSources.length ? ' Backfill in progress: ' + pendingSources.join(', ') + '.' : '';
      status.textContent = (result.report_count
        ? result.report_count.toLocaleString('en-IN') + ' lead numbers · Phone Call Task Modified On Month'
        : 'No leads match the selected dates.') + dateImport + pending;
      if (background) { wrap.scrollLeft = scrollLeft; wrap.scrollTop = scrollTop; }
      // Load these separately to avoid concurrent full scans of the same lead data.
      for (const report of modifiedActivityReports) {
        const activityStatus = $(report.status);
        let activity;
        try {
          activity = await fetchReport({...params, report: report.report, trial_done_only: false});
        } catch (error) {
          if (run !== generation) return;
          activityStatus.textContent = error.message;
          continue;
        }
        if (run !== generation) return;
        paintMonthlyBreakdown($(report.table), activity['monthly_' + report.kind + '_outcomes']);
        showSyncDate(report.title, activity.mapping_watermarks[report.kind + '_completed_at']);
        activityStatus.textContent = (activity.report_count
          ? activity.report_count.toLocaleString('en-IN') + ' lead numbers.'
          : 'No saved ' + report.report + ' match the selected dates.');
      }
      return;
    }
    if (modifiedDetail) {
      $('flowReportTitle').textContent = reportView.selectedOptions[0].textContent;
      const feed = {calls: 'phone', interest: 'phone', trials: 'trial', registrations: 'registration'}[modifiedDetail];
      showSyncDate('flowReportTitle', result.mapping_watermarks[feed + '_completed_at']);
      $('flowScope').textContent = `${result.report_count.toLocaleString('en-IN')} lead numbers · ${result.date_label}`;
      $('flowCoverage').textContent = '';
      $('flowEmpty').hidden = result.report_count > 0;
      $('flowTable').hidden = result.report_count === 0;
      for (const [id, key] of [['flowLeads', 'leads'], ['flowConnected', 'connected'], ['flowTrials', 'trials_done'], ['flowRegistered', 'registrations_done']]) {
        $(id).textContent = (result.summary[key] || 0).toLocaleString('en-IN');
      }
      const scope = {
        calls: 'Counts the latest saved phone outcome by sport and recorded centre. A blank outcome has no recorded call outcome.',
        interest: 'Includes only leads whose saved Lead Outcome is Connected. Groups their connected outcomes by sport and recorded centre.',
        trials: 'Counts leads with a saved trial status by sport and recorded centre. Uses the lead’s Modified On date when the trial date is blank.',
        registrations: 'Counts registration outcomes by sport and recorded centre, including blank outcomes. Uses the lead’s Modified On date when the registration task date is blank.',
      };
      status.textContent = scope[modifiedDetail];
      paint();
      if (background) { wrap.scrollLeft = scrollLeft; wrap.scrollTop = scrollTop; }
      return;
    }
    if (layout) {
      paintLeadSummary(result, view);
      if (background) { wrap.scrollLeft = scrollLeft; wrap.scrollTop = scrollTop; }
      return;
    }
    for(const [id,key]of [['flowLeads','leads'],['flowConnected','connected'],['flowTrials','trials_done'],['flowRegistered','registrations_done']])$(id).textContent=(data.summary[key]||0).toLocaleString();$('flowReportTitle').textContent=view==='registration-after-trial'?'Registration after trial':names[params.report];const workbook=params.source==='workbook';const description=workbook?'Master CRM workbook rows':(params.source==='api'||params.source==='leadsquared')?'API leads':params.source==='manual'?'manual records':'API and manual records';$('flowScope').textContent=`${data.report_count.toLocaleString()} ${workbook?"":"unique "}${description} · ${params.start||'Earliest available'} to ${params.end||'latest available'} · ${data.date_label} in IST · ${params.centre_basis==='mapped'?'Workbook mapped centres':'Recorded locations'}`;
const notes={leads:'One count per distinct Lead Number, grouped by sport and centre. Excel row counts may include repeated Lead Numbers.',overview:'Measures can overlap. Expand a sport to inspect its centres.',calls:'Counts lead numbers by latest saved phone call outcome.',interest:'Only leads whose recorded Lead Outcome is Connected are included.',trials:'Only leads with a recorded or workbook-derived trial status are included.',won:'Counts each lead whose latest saved LeadSquared opportunity status is Won.',registrations:params.trial_done_only?'Only completed-trial leads with a recorded registration status are included.':'Only leads with a recorded registration status are included.'};$('flowStatus').textContent=(workbook?'Counts the workbook’s saved Unique Leads rows by sport and mapped centre.':params.source==='leadsquared'?'Counts distinct Prospect IDs by the raw LeadSquared Sport field.':notes[params.report])+(params.centre_basis==='mapped'?` ${data.unmapped_centres.toLocaleString()} leads have no matching centre mapping.`:'')+(data.undated?` ${data.undated.toLocaleString()} selected leads have no ${data.date_label} date.`:'');$('flowEmpty').hidden=data.report_count>0;$('flowTable').hidden=data.report_count===0;if (params.report === 'won') {
  const stamp = data.mapping_watermarks.opportunity_completed_at || data.mapping_watermarks.enrichment_completed_at;
  if (params.basis === 'created') showSyncDate('flowReportTitle', stamp);
  const freshness = stamp
    ? 'Last opportunity import: ' + new Date(stamp).toLocaleString('en-IN', {timeZone:'Asia/Kolkata'}) + ' IST.'
    : 'No completed opportunity import is recorded.';
  $('flowStatus').textContent += ' ' + freshness;
  $('flowCoverage').textContent = freshness;
  paint();
  if(background){wrap.scrollLeft=scrollLeft;wrap.scrollTop=scrollTop}
  return;
}
if (['calls', 'interest', 'trials', 'registrations'].includes(params.report)) {
  const activities = params.report === 'registrations'
    ? (params.trial_done_only ? ['trial', 'registration'] : ['registration'])
    : [params.report === 'trials' ? 'trial' : 'phone'];
  if (params.basis === 'created') {
    showSyncDate('flowReportTitle', earliestSync(...activities.map(activity => data.mapping_watermarks[activity + '_completed_at'])));
  }
  const imports = activities.map(activity => {
    const stamp = data.mapping_watermarks[activity + '_completed_at'];
    const lastImport = stamp ? new Date(stamp).toLocaleString('en-IN', {timeZone:'Asia/Kolkata'}) + ' IST' : 'unavailable';
    return 'Last ' + activity + ' activity import: ' + lastImport + '.';
  });
  const freshness = imports.join(' ') + ' Lead sync runs separately.';
  if (params.report === 'calls' && params.basis === 'modified') {
    $('flowStatus').textContent += ' Only leads with a saved phone call task modification timestamp are included.';
  }
  $('flowStatus').textContent += ' ' + freshness;
  $('flowCoverage').textContent = freshness;
  paint();
  if(background){wrap.scrollLeft=scrollLeft;wrap.scrollTop=scrollTop}
  return;
}
if (params.basis === 'created' && !workbook) showSyncDate('flowReportTitle', data.completed_at);
const synced=data.completed_at?new Date(data.completed_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}):'not yet completed';const pending=['phone_completed_at','trial_completed_at','registration_completed_at'].filter(k=>!data.mapping_watermarks[k]);$('flowCoverage').textContent=workbook?'Master CRM workbook snapshot. Choose API and manual records in Filters for the live view.':`Last completed sync: ${synced}${data.completed_at?' IST':''}. Current sync: ${data.sync.state}. ${pending.length?'Some activity backfills are pending; counts are partial.':'Activity backfills have completed.'} API totals include accumulated accessible records; deleted or inaccessible leads may remain in saved history. ${data.summary.manual||0} manual records are included in this selected population.`;paint();if(background){wrap.scrollLeft=scrollLeft;wrap.scrollTop=scrollTop}
  } catch (error) {
    if (run !== generation) return;
    status.textContent = error.message;
    if (monthlyModified && !background) {
      for (const report of modifiedActivityReports) $(report.status).textContent = 'Use Refresh report to retry.';
    }
    if (background) window.dispatchEvent(new CustomEvent('crm:refreshfailed'));
  } finally {
    if (run === generation) {
      content.removeAttribute('aria-busy');
      $('flowRefresh').disabled = false;
      if (data) for (const id of ['flowExportExcel','flowExportCsv','flowSaveToggle']) $(id).disabled = false;
      loading = false;
      if (active && pendingReload) {
        pendingReload = false;
        load({background:true});
      } else if (active) timer = setTimeout(() => load({background:true}), 60000);
    }
  }
}
window.SportsFlow={open(){if(active)return;active=true;document.body.classList.add('sportsView');$('sportsFlow').hidden=false;$('sportsTab').setAttribute('aria-pressed','true');$('masterTab').setAttribute('aria-pressed','false');$('uniqueTab').setAttribute('aria-pressed','false');showDateView(null)},close(){$('flowReportContent').removeAttribute('aria-busy');if(filterDrawer.open)filterDrawer.close();active=false;loading=false;pendingReload=false;++generation;clearTimeout(timer);document.body.classList.remove('sportsView');$('sportsFlow').hidden=true;$('sportsTab').setAttribute('aria-pressed','false')}};
function refreshSavedChanges(){clearTimeout(savedTimer);if(document.querySelector('.flowSavedRename')){savedTimer=setTimeout(refreshSavedChanges,1500);return}refreshSaved().catch(()=>window.dispatchEvent(new CustomEvent('crm:refreshfailed')))}
window.addEventListener('crm:datachanged',()=>{refreshSavedChanges();if(active)load({background:true})});
$('flowFilters').onsubmit=event=>{event.preventDefault();filterDrawer.close();expanded.clear();load()};for(const id of ['flowCentreBasis','flowLayout','flowSource','flowSport','flowCentre','flowTrialOnly'])$(id).onchange=()=>{if(id==='flowSport'||id==='flowCentreBasis'||id==='flowSource')$('flowCentre').value='';if(id==='flowSource')$('flowSport').value='';expanded.clear();load()};$('flowRefresh').onclick=()=>load();$('flowReset').onclick=()=>{const basis=$('flowBasis').value,report=$('flowReport').value,source=$('flowSource').value;$('flowFilters').reset();$('flowReport').value=report;$('flowSource').value=source;resetDates();showDateView(basis);expanded.clear();load()};$('flowExpand').onclick=()=>{if(!data)return;const all=data.rows.every(r=>expanded.has(r.name));expanded.clear();if(!all)for(const r of data.rows)expanded.add(r.name);paint()};controls();
})();
