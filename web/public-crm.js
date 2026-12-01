async function loadLeadTotal() {
  const total = document.getElementById('lead-total');
  try {
    const response = await fetch('/api/public/summary');
    if (!response.ok) throw new Error('Could not load the CRM total.');
    const data = await response.json();
    total.textContent = new Intl.NumberFormat('en-IN').format(data.total_unique);
  } catch {
    total.textContent = 'Lead totals are temporarily unavailable.';
  }
}

loadLeadTotal();
