const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const path = require('node:path');
let token='one',requests=[],events=0,scheduled=null,hidden=false,fail=false,release=null;
const listeners={},documentListeners={};
const context={console,CustomEvent:class{constructor(type){this.type=type}},document:{get hidden(){return hidden},addEventListener:(name,fn)=>documentListeners[name]=fn},window:{addEventListener:(name,fn)=>listeners[name]=fn,dispatchEvent:event=>{if(event.type==='crm:datachanged')events++}},setTimeout:fn=>{scheduled=fn;return 1},clearTimeout:()=>{},fetch:async url=>{requests.push(url);if(release)await new Promise(resolve=>{release=resolve});if(fail)throw Error('offline');return{ok:true,json:async()=>({revision:token})}}};
vm.createContext(context);vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/updates.js'),'utf8'),context);
const settle=()=>new Promise(setImmediate);
(async()=>{
 await settle();assert.equal(events,1);assert.equal(requests.length,1);
 await scheduled();assert.equal(events,1,'Unchanged data must not rebuild views');
 token='two';await scheduled();assert.equal(events,2,'New committed revision refreshes views');
 listeners['crm:refreshfailed']();await scheduled();assert.equal(events,3,'A failed view refresh is retried');
 fail=true;await scheduled();assert.equal(events,3,'Network errors preserve the last good revision');fail=false;
 const before=requests.length;hidden=true;documentListeners.visibilitychange();assert.equal(requests.length,before,'Hidden tabs make no database polls');
 hidden=false;token='three';documentListeners.visibilitychange();await settle();assert.equal(events,4,'Returning to the tab catches up immediately');
 assert(requests.every(url=>url==='/api/crm/revision'),'Polling must never start sync or request upstream leads');
 console.log('Passed: revision refresh, unchanged-data suppression, retry, hidden-tab pause, saved-data-only requests.');
})().catch(error=>{console.error(error);process.exitCode=1});
