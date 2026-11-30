/* Watch saved database revisions, independently of optional LeadSquared sync. */
(function(){
let revision=null,timer=null,inFlight=false;
async function check(){
 clearTimeout(timer);
 if(document.hidden||inFlight)return;
 inFlight=true;
 try{
  const response=await fetch('/api/crm/revision');
  if(!response.ok)throw Error('Saved data check unavailable');
  const data=await response.json();
  if(typeof data.revision==='string'&&data.revision!==revision){
   revision=data.revision;
   window.dispatchEvent(new CustomEvent('crm:datachanged'));
  }
 }catch{/* Keep the last good display; retry without connecting to LeadSquared. */}
 finally{inFlight=false;if(!document.hidden)timer=setTimeout(check,5000)}
}
document.addEventListener('visibilitychange',()=>{clearTimeout(timer);if(!document.hidden)check()});
window.addEventListener('online',check);
window.addEventListener('crm:refreshfailed',()=>{revision=null});
check();
})();
