/* Monthly referral discounts and SFL coin activity from saved reports. */
(() => {
  const byId = id => document.getElementById(id);
  const report = byId('referralReport');
  const month = byId('referralMonth');
  const sport = byId('referralSport');
  const status = byId('referralStatus');
  const retry = byId('referralRetry');
  const table = byId('referralTable');
  const importForm = byId('referralImport');
  const importToggle = byId('referralImportToggle');
  const importStatus = byId('referralImportStatus');
  const numbers = new Intl.NumberFormat('en-IN');
  const columns = ['Total value (₹)', 'Referral discount (₹)', 'SFL coin value (₹)',
    'Coins credited', 'Coins used', 'Coins used for enrollment', 'Coins used for coupons',
    'Coupon value (₹)', 'Coins used for venue booking', 'Coins expired'];
  let reports;
  let loading = false;
  let active = false;

  function options(control, values, allLabel) {
    const choices = values.map(([value, label]) => new Option(label, value));
    if (allLabel) choices.unshift(new Option(allLabel, ''));
    control.replaceChildren(...choices);
    control.disabled = false;
  }

  function isTotal(label) {
    return label === 'TOTAL' || label.startsWith('>>');
  }

  function render() {
    const selected = reports[Number(report.value)];
    const rows = selected.rows.filter(row => (!month.value || row[0] === month.value)
      && (!sport.value || row[1] === sport.value));
    const dimensions = selected.byCentre ? ['Month', 'Sport', 'Coaching centre'] : ['Month', 'Sport'];
    const header = document.createElement('tr');
    for (const [index, label] of [...dimensions, ...columns].entries()) {
      const cell = document.createElement('th');
      cell.scope = 'col';
      cell.textContent = label;
      if (index < dimensions.length) cell.className = 'referralDimension';
      header.append(cell);
    }
    const body = document.createDocumentFragment();
    for (const row of rows) {
      const tr = document.createElement('tr');
      tr.classList.toggle('referralTotal', isTotal(row[1]));
      for (const [index, value] of row.entries()) {
        const cell = document.createElement(index === 1 ? 'th' : 'td');
        if (index === 1) cell.scope = 'row';
        if (index < dimensions.length) cell.className = 'referralDimension';
        cell.textContent = typeof value === 'number' ? numbers.format(value) : (value ?? '');
        tr.append(cell);
      }
      body.append(tr);
    }
    table.tHead.replaceChildren(header);
    table.tBodies[0].replaceChildren(body);
    status.textContent = rows.length ? `${rows.length} report rows` : 'No rows match these filters.';
    byId('referralTableWrap').hidden = rows.length === 0;
    byId('referralSource').textContent = selected.source;
  }

  function selectReport() {
    const {rows} = reports[Number(report.value)];
    const months = [...new Set(rows.map(row => row[0]))];
    const sports = [...new Set(rows.map(row => row[1]).filter(label => !isTotal(label)))];
    options(month, months.map(value => [value, value]), 'All months');
    options(sport, sports.sort((a, b) => a.localeCompare(b)).map(value => [value, value]), 'All sports');
    render();
  }

  async function load(importedMonth = '') {
    if (loading || (reports && !importedMonth)) return;
    loading = true;
    retry.hidden = true;
    status.textContent = 'Loading referral and coin spends…';
    try {
      const response = await fetch('/assets/referral-spend.json');
      if (!response.ok) throw Error('Report unavailable');
      const data = await response.json();
      if (!data.reports.length) {
        status.textContent = 'Waiting for the first Metabase email import.';
        retry.hidden = false;
        return;
      }
      options(report, data.reports.map(({label}, index) => [index, label]));
      reports = data.reports;
      selectReport();
      if (importedMonth) {
        month.value = importedMonth;
        render();
      }
    } catch {
      reports = undefined;
      status.textContent = 'Could not load the saved referral reports.';
      retry.hidden = false;
    } finally {
      loading = false;
    }
  }

  report.onchange = selectReport;
  month.onchange = sport.onchange = render;
  retry.onclick = () => load();
  importToggle.onclick = () => {
    importForm.hidden = !importForm.hidden;
    importToggle.setAttribute('aria-expanded', String(!importForm.hidden));
    if (!importForm.hidden) byId('referralImportMonth').focus();
  };
  importForm.onsubmit = async event => {
    event.preventDefault();
    const file = byId('referralImportFile').files[0];
    if (!file) return;
    const submit = byId('referralImportSave');
    if (file.size > 4 * 1024 * 1024) {
      importStatus.textContent = 'Choose an XLSX export smaller than 4 MB.';
      return;
    }
    submit.disabled = true;
    importStatus.textContent = 'Importing monthly report…';
    try {
      const params = new URLSearchParams({month: byId('referralImportMonth').value});
      const response = await fetch('/api/referral-spend/import?' + params, {
        method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file,
      });
      const result = await response.json();
      if (!response.ok) throw Error(typeof result.detail === 'string' ? result.detail : 'Choose a valid month and XLSX report.');
      byId('referralImportFile').value = '';
      importStatus.textContent = `${result.month}: ${result.rows} rows imported.`;
      await load(result.month);
    } catch (error) {
      importStatus.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
  window.ReferralSpend = {
    open() {
      if (active) return;
      active = true;
      document.body.classList.add('referralSpendView');
      byId('referralSpend').hidden = false;
      for (const id of ['masterTab', 'uniqueTab', 'sportsTab', 'enrollmentsTab']) {
        byId(id).setAttribute('aria-pressed', 'false');
      }
      byId('referralSpendTab').setAttribute('aria-pressed', 'true');
      window.scrollTo({top: 0});
      load();
    },
    close() {
      if (!active) return;
      active = false;
      document.body.classList.remove('referralSpendView');
      byId('referralSpend').hidden = true;
      byId('referralSpendTab').setAttribute('aria-pressed', 'false');
    },
  };
})();
