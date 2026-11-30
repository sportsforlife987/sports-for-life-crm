(function(root){
  function key(row){
    const number=row.ProspectAutoId;
    if(number!==null&&number!==undefined&&String(number).trim()!=='')return 'number:'+String(number).trim();
    const id=row.ProspectID;
    return id&&String(id).trim()?'id:'+String(id).trim():null;
  }
  function timestamp(value){
    if(!value)return -Infinity;
    let v=String(value).trim().replace(' ','T');
    if(!/[zZ]$|[+-]\d\d:\d\d$/.test(v))v+='Z';
    const result=Date.parse(v);
    return Number.isFinite(result)?result:-Infinity;
  }
  function unique(rows){
    const indexed=new Map();let missing=0;
    for(const row of rows){
      const id=key(row);
      if(!id){missing++;continue}
      const old=indexed.get(id);
      if(!old||timestamp(row.ModifiedOn)>=timestamp(old.ModifiedOn))indexed.set(id,row);
    }
    return {rows:[...indexed.values()].sort((a,b)=>timestamp(b.ModifiedOn)-timestamp(a.ModifiedOn)),missing};
  }
  const api={key,timestamp,unique};
  if(typeof module!=='undefined'&&module.exports)module.exports=api;
  else root.LeadData=api;
})(typeof window==='undefined'?globalThis:window);
