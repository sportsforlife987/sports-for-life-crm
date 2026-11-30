const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const path = require('node:path');
const hosted = process.env.TEST_HOSTED === '1';
const elements=new Map();let requests=0,aborted=0,crmStarts=0,crmStops=0,hostedStarts=0;
const get=id=>{if(!elements.has(id))elements.set(id,{value:id==='source'?'live':id==='start'?'2026-11-05':id==='end'?'2026-11-05':'',disabled:false,textContent:'',hidden:false,classList:{toggle(){}},setAttribute(){},addEventListener(){},reportValidity(){return true}});return elements.get(id)};
const context={Intl,Date,Set,Map,URLSearchParams,AbortController,setTimeout,clearTimeout,console,window:{CRM:{start(){crmStarts++},stop(){crmStops++},startHosted(){hostedStarts++}}},document:{getElementById:get,querySelectorAll:()=>[],addEventListener(){}},fetch:(url,options)=>{
 if(url==='/api/status')return Promise.resolve({ok:true,json:async()=>({connected:true,hosted})});
 requests++;
 return new Promise((resolve,reject)=>options.signal.addEventListener('abort',()=>{aborted++;reject(new DOMException('Stopped','AbortError'))}));
}};
vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/app.js'),'utf8'),context);
(async()=>{
 await new Promise(setImmediate);
 assert.equal(requests,0,'Configured credentials must not fetch leads on page load');
 assert.equal(crmStarts,0,'Saved CRM initialization must not start backend sync');
 assert.equal(hostedStarts,Number(hosted),'Only the hosted dashboard starts automatic saved-data sync');
 if (hosted) {
   assert.equal(get('connectionLabel').textContent,'LeadSquared connected');
   assert.equal(get('source').value,'live');
   assert.equal(get('hostedSignOut').hidden,false);
   get('filters').onsubmit({preventDefault(){}});
   assert.equal(requests,1,'Hosted preview can fetch leads immediately');
   get('stopLive').onclick();
   await new Promise(setImmediate);
   assert.equal(aborted,1);
   get('connectionToggle').onclick();
   assert.equal(requests,2,'Hosted preview can resume');
   get('stopLive').onclick();
   assert.equal(crmStarts+crmStops,0,'Hosted preview never starts or stops the local worker');
   console.log('Passed: hosted preview defaults to connected and uses request-scoped fetching.');
   return;
 }
 assert.equal(get('connectionLabel').textContent,'LeadSquared disconnected');
 assert.equal(get('stopLive').disabled,true);assert.equal(get('startLive').disabled,false);
 assert.notEqual(get('livePreview').open,true,'Live preview stays collapsed until explicitly opened');
 await vm.runInContext('load()',context);assert.equal(requests,0,'Live search cannot start implicitly');
 get('connectionToggle').onclick();await new Promise(setImmediate);
 assert.equal(requests,1);assert.equal(crmStarts,1);assert.equal(get('connectionLabel').textContent,'LeadSquared connected');
 assert.equal(get('stopLive').disabled,false);
 get('connectionToggle').onclick();await new Promise(setImmediate);
 assert.equal(aborted,1);assert.equal(get('startLive').disabled,false);assert.equal(get('stopLive').disabled,true);
 assert.equal(crmStops,1,'Disconnect must pause backend sync as well as preview');
 const message=get('message').textContent;
 await vm.runInContext('load()',context);assert.equal(requests,1,'Stopped mode must block more lead requests');
 assert.match(message,/preserved/);
 get('connectionToggle').onclick();assert.equal(get('connectionLabel').textContent,'LeadSquared connected');assert.equal(requests,2,'Start must work again after stopping');get('stopLive').onclick();
 assert.equal(crmStarts,2,'Backend sync resumes only after another explicit click');
 console.log('Passed: saved-data startup makes zero live requests, explicit start, abort/pause, blocked implicit requests, explicit resume.');
})();
