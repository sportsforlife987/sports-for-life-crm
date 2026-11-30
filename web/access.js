const form = document.querySelector('form');
const feedback = form.querySelector('[role="alert"]');
const submit = form.querySelector('button');

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  feedback.hidden = true;
  submit.disabled = true;
  try {
    const response = await fetch(form.action, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(Object.fromEntries(new FormData(form))),
    });
    const result = await response.json();
    if (!response.ok) {
      feedback.textContent = result.detail || 'Try again.';
      feedback.hidden = false;
      return;
    }
    location.assign(result.next);
  } catch {
    feedback.textContent = 'Could not reach the CRM. Try again.';
    feedback.hidden = false;
  } finally {
    submit.disabled = false;
  }
});

form.hidden = false;
