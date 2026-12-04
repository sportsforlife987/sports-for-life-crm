/* Watch saved database revisions, independently of optional LeadSquared sync. */
(function(){
const checkInterval=30000,maxRetryInterval=120000;
let revision=null,timer=null,inFlight=false,delay=checkInterval,refreshFailed=false;
async function check(){
 clearTimeout(timer);
 if(document.hidden||inFlight)return;
 inFlight=true;
 try{
  const response=await fetch('/api/crm/revision');
  if(!response.ok)throw Error('Saved data check unavailable');
  const data=await response.json();
  delay=checkInterval;
  if(typeof data.revision==='string'&&(data.revision!==revision||refreshFailed)){
   revision=data.revision;
   refreshFailed=false;
   window.dispatchEvent(new CustomEvent('crm:datachanged'));
  }
 }catch{delay=Math.min(delay*2,maxRetryInterval)}
 finally{inFlight=false;if(!document.hidden)timer=setTimeout(check,delay)}
}
document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden)check()});
window.addEventListener('online',check);
window.addEventListener('crm:refreshfailed',()=>{refreshFailed=true});
check();
})();
