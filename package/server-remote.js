'use strict';
const byId=id=>document.getElementById(id);
let csrf='', unmount=null;
function signOut(){
  csrf=''; if(unmount)unmount(); unmount=null;
  byId('login').hidden=false; byId('logout').hidden=true; byId('client').hidden=true; byId('password').value='';
}
async function api(path,data){
  const res=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',credentials:'same-origin',cache:'no-store',
    headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:data===undefined?undefined:JSON.stringify(data)});
  const value=await res.json();
  if(!res.ok){
    if(res.status===401 || res.status===403)signOut();
    throw Error(value.error||'Запрос не выполнен');
  }
  if(path==='server/state')value.observed_at=Date.parse(res.headers.get('Date'))/1000;
  return value;
}
function signIn(session){
  if(!session.sections.includes('server'))throw Error('Внешний доступ к Server выключен.');
  csrf=session.csrf; byId('login').hidden=true; byId('logout').hidden=false;
  byId('client').hidden=!session.sections.includes('client'); byId('message').textContent='';
  if(unmount)unmount();
  const samples=[];
  unmount=mountAmneziaServer(byId('server'),(action,data)=>api('server/'+action,data),{
    drawTraffic(root,metric,at){
      const row=document.createElement('div'), label=document.createElement('span'), rates=document.createElement('span');
      row.className='line'; label.textContent='Скорость'; rates.className='rates';
      for (const [cls,arrow,n] of [['rx','↓',metric.received_bps],['tx','↑',metric.sent_bps]]) {
        const value=document.createElement('span'); value.className=cls; value.textContent=arrow+' '+remoteRate(n); rates.append(value);
      }
      row.append(label,rates);
      root.replaceChildren(row,remoteThroughput('server',samples,at/1000,metric));
    }
  });
}
byId('form').onsubmit=async e=>{
  e.preventDefault();
  try{signIn(await api('login',{password:byId('password').value}));}
  catch(error){byId('message').textContent=error.message;}
  finally{byId('password').value='';}
};
byId('logout').onclick=async()=>{
  try{await api('logout',{}); signOut();}catch(error){byId('message').textContent=error.message;}
};
api('session').then(signIn).catch(signOut);
