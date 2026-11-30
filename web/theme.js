(function(){
  const media=window.matchMedia('(prefers-color-scheme: dark)');
  let saved=null;
  try{saved=localStorage.getItem('sfl-theme')}catch{}
  function apply(theme){
    document.documentElement.dataset.theme=theme;
    const button=document.getElementById('themeToggle');
    if(button){
      const dark=theme==='dark';
      button.setAttribute('aria-label',dark?'Switch to light mode':'Switch to dark mode');
      button.setAttribute('title',dark?'Switch to light mode':'Switch to dark mode');
      button.setAttribute('aria-pressed',String(dark));
      document.getElementById('themeLabel').textContent=dark?'Light mode':'Dark mode';
    }
  }
  apply(saved==='light'||saved==='dark'?saved:media.matches?'dark':'light');
  media.addEventListener('change',event=>{if(!saved)apply(event.matches?'dark':'light')});
  document.addEventListener('DOMContentLoaded',()=>{
    apply(document.documentElement.dataset.theme);
    document.getElementById('themeToggle').addEventListener('click',()=>{
      saved=document.documentElement.dataset.theme==='dark'?'light':'dark';
      try{localStorage.setItem('sfl-theme',saved)}catch{}
      apply(saved);
    });
    const sidebar=document.getElementById('sidebar');
    const navToggle=document.getElementById('navToggle');
    navToggle.addEventListener('click',()=>{
      const open=sidebar.classList.toggle('expanded');
      navToggle.setAttribute('aria-expanded',String(open));
      navToggle.title=open?'Collapse navigation':'Expand navigation';
      if(!open)navToggle.blur();
    });
    document.addEventListener('click',event=>{
      if(!sidebar.contains(event.target)){
        sidebar.classList.remove('expanded');navToggle.setAttribute('aria-expanded','false');
      }
    });
    sidebar.addEventListener('keydown',event=>{
      if(event.key==='Escape'){
        sidebar.classList.remove('expanded');navToggle.setAttribute('aria-expanded','false');
        if(sidebar.contains(document.activeElement))document.activeElement.blur();
      }
    });
    function navigation(){
      const hash=location.hash||'#dashboard';
      document.querySelectorAll('.sidebar nav a').forEach(link=>{
        const current=link.getAttribute('href')===hash;
        link.classList.toggle('active',current);
        if(current)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');
      });
    }
    window.addEventListener('hashchange',navigation);navigation();
  });
})();
