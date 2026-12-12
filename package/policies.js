/* This file is composed into the authenticated UniFi Client tab only.
 * UniFi remains the sole owner of its routing policies. */
const policyId=value=>typeof value==='string' && /^[\w-]{1,128}$/.test(value);
function uniObject(row){
  const {hits,last_hit,...original}=row;
  const r=row.route;
  if(!r||!policyId(row.id)||typeof r.enabled!=='boolean'||(!r.enabled&&!r.network_id))return null;
  const types=['domains','ip_addresses','regions','apps'].filter(k=>r[k]?.enabled);
  const target=r.all_traffic?'INTERNET':types.length===1?({domains:'DOMAIN',ip_addresses:'IP',regions:'REGION'}[types[0]]):'OTHER';
  const devices=Array.isArray(row.targets)?row.targets.map(t=>t.type==='MAC'?{type:'CLIENT',client_mac:t.value}:{type:t.type,network_id:t.value}):[];
  // Objects can be paused while Route, Secure and QoS stay configured.
  // Network treats an absent top-level enabled flag as active.
  const paused=row.enabled===false;
  if(!('enabled' in row))original.enabled=true;
  const malformed='enabled' in row&&typeof row.enabled!=='boolean';
  return {_id:'obj-'+row.id,original,description:row.name,enabled:!malformed&&!paused&&r.enabled,network_id:r.network_id,
    kill_switch_enabled:r.kill_switch,matching_target:target,target_devices:devices,
    no_edit:!!(malformed||!r.enabled||row.attr_no_edit||row.no_edit||!devices.length||typeof r.all_traffic!=='boolean'||(r.all_traffic&&types.length))};
}
function gatewayRoutes(path,hash,send){
  const sites=[path,hash].map(s=>s.match(/(?:^|\/)network\/([\w-]+)\/settings(?:\/|$)/)?.[1]).filter(Boolean);
  if(new Set(sites).size!==1)throw Error('Откройте настройки VPN в локальной консоли UniFi.');
  const url='/proxy/network/v2/api/site/'+sites[0]+'/',obj='object-oriented-network-config';
  let token='',objects=true;
  async function call(path,method='GET',record){
    if(record&&!token)throw Error('Обновите список для подтверждения прав UniFi.');
    const res=await send(url+path,{method,credentials:'same-origin',cache:'no-store',redirect:'error',
      headers:record?{'Content-Type':'application/json','X-CSRF-Token':token}:{Accept:'application/json'},
      body:record?JSON.stringify(record):undefined});
    token=res.headers.get('X-CSRF-Token')||token;
    if(path===obj+'s'&&res.status===404){objects=false;return []}
    if(!res.ok)throw Error('UniFi отклонила запрос (HTTP '+res.status+').');
    if(record&&res.status===204)return;
    const data=await res.json();
    if(data?.meta?.rc==='error')throw Error('UniFi отклонила изменение политики.');
    if(record)return data;
    const rows=[data,data?.data,data?.traffic_routes,data?.trafficRoutes,data?.items].find(Array.isArray);
    if(!rows||!rows.every(r=>r&&typeof r==='object'&&!Array.isArray(r)))throw Error('Изменился формат ответа UniFi. Изменения отключены.');
    return rows;
  }
  async function list(){
    const routes=await call('trafficroutes');
    const items=await call(obj+'s');
    return [...routes.filter(r=>!r.original&&!r.generated&&!r.object_id&&!r.object_oriented_network_config_id&&!String(r._id).startsWith('obj_')),
      ...items.map(uniObject).filter(Boolean)];
  }
  async function update(r){
    if(!policyId(r._id))throw Error('Неверный ID политики.');
    if(r.original){
      if(!objects||!policyId(r.original.id)||r._id!=='obj-'+r.original.id)throw Error('Неверный ID объекта.');
      return call(obj+'/'+r.original.id,'PUT',r.original)
    }
    return call('trafficroutes/'+r._id,'PUT',r)
  }
  async function exits(){
    if(sites[0]!=='default')return [];
    const res=await send('/proxy/network/awg-native/panel/exits',{credentials:'same-origin',cache:'no-store',redirect:'error'});
    const rows=res.ok?await res.json():null;
    return Array.isArray(rows)?rows:[]
  }
  async function sources(){
    if(sites[0]!=='default')return [];
    const res=await send('/proxy/network/awg-native/panel/sources',{credentials:'same-origin',cache:'no-store',redirect:'error'});
    const rows=res.ok?await res.json():null;
    return Array.isArray(rows)?rows:[]
  }
  return {list,update,exits,sources,create:r=>call(obj,'POST',r),site:sites[0],get objects(){return objects}};
}
function peerRoute(peer,kind,input,network,kill){
  const values=Array.from(new Set(input.trim().toLowerCase().split(/[\s,]+/)));
  const field=kind==='DOMAIN'?'domains':'ip_addresses';
  if(!policyId(network)||peer?.native?.mode!=='unifi'||!/^([a-f0-9]{2}:){5}[a-f0-9]{2}$/i.test(peer.native.mac)||!['DOMAIN','IP'].includes(kind))
    throw Error('Выберите устройство в режиме «По правилам UniFi» и VPN.');
  const valid=value=>kind==='DOMAIN'?value.length<=253&&/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(value):
    /^(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\/(?:[1-9]|[12]\d|3[0-2]))?$/.test(value);
  if(values.length>64||!values.every(valid))throw Error('Проверьте адреса. Укажите до 64 доменов или IPv4-адресов и подсетей.');
  const off={enabled:false,values:[]},limit={enabled:false,limit:10000,burst:'DISABLED'};
  const scope={domains:off,ip_addresses:off,regions:off,apps:off};
  return {name:(peer.name+' · AWG · '+values[0]).slice(0,63),target_type:'CLIENTS',targets:[{type:'MAC',value:peer.native.mac}],
    secure:{enabled:false,internet:{mode:'BLOCKLIST',everything:true}},
    route:{...scope,enabled:true,all_traffic:false,[field]:{enabled:true,values},kill_switch:kill,network_id:network},
    qos:{...scope,enabled:false,mode:'LIMIT',all_traffic:true,download_limit:limit,upload_limit:limit}};
}
const policyName=r=>r.description||r.name||'Без названия';
function outputName(id,networks){
  if(!id)return 'По умолчанию';
  const network=networks.find(n=>n._id===id);
  if(!network)return 'Выход недоступен';
  const title=typeof network.name==='string'&&network.name!==id?network.name.trim():'';
  const port=String(network.group||network.networkgroup||'').toUpperCase();
  if(network.purpose==='wan'){
    const name=/^WAN\d*$/.test(port)?port:'WAN';
    return title&&title.toUpperCase()!==name?title+' · '+name:name;
  }
  return title||'VPN без названия'
}
function canEditRoute(r){
  return policyId(r._id)&&!r.attr_no_edit&&!r.no_edit&&!r.next_hop&&!r.interface&&!r.vpn_client_id&&
    typeof r.enabled==='boolean'&&typeof r.kill_switch_enabled==='boolean'&&Array.isArray(r.target_devices)&&
    ['INTERNET','DOMAIN','IP','REGION'].includes(r.matching_target);
}
function planRoutes(routes,ids,op,target,vpns){
  const key={vpn:'network_id',on:'enabled',off:'enabled',protect:'kill_switch_enabled',unprotect:'kill_switch_enabled'}[op];
  if(!key||!ids.length)throw Error('Выберите правила и действие.');
  if(op==='vpn'&&(!policyId(target)||!vpns.some(n=>n._id===target&&n.purpose==='vpn-client'&&n.enabled===true)))
    throw Error('Выберите включённый VPN.');
  const desired=op==='vpn'?target:op==='on'||op==='protect';
  return ids.map(id=>{
    const candidates=routes.filter(r=>r._id===id),r=candidates[0];
    if(candidates.length!==1||!canEditRoute(r)||(op==='vpn'&&!policyId(r.network_id)))
      throw Error('Это правило можно изменить только в UniFi.');
    const routeKey=key==='kill_switch_enabled'?'kill_switch':key;
    if(key==='enabled'&&(r.original?.secure?.enabled||r.original?.qos?.enabled))
      throw Error('У объекта есть другие действия. Приостановите его в Objects.');
    const after=!r.original?{...r,[key]:desired}:key==='enabled'?uniObject({...r.original,enabled:desired}):
      uniObject({...r.original,route:{...r.original.route,[routeKey]:desired}});
    return {before:r,after,key};
  }).filter(item=>item.before[key]!==desired);
}
function routeShape(record){
  return JSON.stringify(record,(_,v)=>v && typeof v==='object'&&!Array.isArray(v)
    ?Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])):v);
}
function changedRoutes(previous,next,selected){
  return [...new Set(selected.filter(Boolean))].some(id=>{
    const before=previous.filter(r=>r._id===id),after=next.filter(r=>r._id===id);
    return before.length!==1||after.length!==1||routeShape(before[0])!==routeShape(after[0]);
  });
}
function whenPolicyVisible(refresh){
  let timer;
  const resume=()=>{
    clearTimeout(timer);
    if(!document.hidden)timer=setTimeout(refresh,200);
  };
  window.addEventListener('focus',resume);
  document.addEventListener('visibilitychange',resume);
  return ()=>{
    clearTimeout(timer);
    window.removeEventListener('focus',resume);
    document.removeEventListener('visibilitychange',resume);
  };
}
async function applyRouteChanges(api,changes,record){
  for(const item of changes){
    const find=async()=>{
      const rows=(await api.list()).filter(r=>r._id===item.before._id);
      if(rows.length!==1||!canEditRoute(rows[0]))throw Error('Не удалось однозначно определить правило в UniFi.');
      return rows[0];
    };
    const current=await find();
    if(routeShape(current)!==routeShape(item.before))
      throw Error('Правило «'+policyName(current)+'» изменилось в UniFi. Обновите список.');
    let error;
    try{await api.update(item.after)}catch(e){error=e}
    const actual=await find();
    if(routeShape(actual)===routeShape(item.after)){
      record({before:actual,after:current,key:item.key});
    }else{
      throw error||Error('Не удалось подтвердить изменение «'+policyName(current)+'». Проверьте правило в UniFi.');
    }
  }
}
function ruleSource(row,devices,names){
  const sources=(row.target_devices||[]).map(d=>{
    const key=d.client_mac||d.network_id||d.network||d.mac;
    if(d.type==='ALL'||d.type==='ALL_CLIENTS')return 'Все устройства';
    const peer=key&&devices.find(p=>p.native.mac===key);
    if(peer)return peer.name+' · AWG';
    if(key&&names.get(key))return names.get(key);
    if(d.client_mac)return 'Устройство '+d.client_mac.slice(-5);
    return d.name||(['NETWORK','NETWORKS'].includes(d.type)?'Сеть':'Группа устройств');
  });
  return sources.length?sources:['В UniFi'];
}
function ruleTargets(row){
  const mode=row.matching_target,r=row.original?.route;
  if(mode==='INTERNET')return ['Весь трафик'];
  const values=mode==='DOMAIN'?r?.domains?.values||row.domains:mode==='IP'?r?.ip_addresses?.values||row.ip_addresses:
    mode==='REGION'?r?.regions?.values||row.regions:[];
  const result=(Array.isArray(values)?values:[]).map(o=>typeof o==='string'?o:o?.domain||o?.ip||o?.value||o?.name)
    .filter(x=>typeof x==='string'&&x);
  return result.length?result:[{DOMAIN:'Домены',IP:'IP-адреса',REGION:'Регионы'}[mode]||'Другое'];
}
function PolicyEditor({native,policyPath,onRefresh,lock,peers,focus}){
  const devices=(peers||[]).filter(p=>p.native?.mac);
  const [mac,byPeer]=React.useState(focus||''),[newRule,openRule]=React.useState(false),[kind,scope]=React.useState('DOMAIN');
  const [values,type]=React.useState(''),[kill,guard]=React.useState(true),[exit,pick]=React.useState('');
  const peer=devices.find(p=>p.native.mac===mac);
  const forPeer=r=>devices.filter(p=>r.target_devices?.some?.(d=>d?.client_mac?.toLowerCase?.()===p.native.mac));

  const [list,show]=React.useState([]),[ids,choose]=React.useState([]),[query,search]=React.useState(''),[via,filter]=React.useState('');
  const [operation,action]=React.useState('vpn'),[target,destination]=React.useState('');
  const [review,preview]=React.useState(null),[undo,restore]=React.useState([]),[busy,wait]=React.useState(false);
  const [error,warn]=React.useState(''),[info,say]=React.useState('');
  const running=React.useRef(false),client=React.useRef(null);
  const [outputs,setOutputs]=React.useState([]),[sources,setSources]=React.useState([]);
  const [status,setStatus]=React.useState(''),[filters,setFilters]=React.useState(false),[bulk,setBulk]=React.useState(false);
  const [expanded,expand]=React.useState(''),[createMac,createFor]=React.useState('');
  const sourceNames=new Map(sources.map(s=>[s.id,s.name]));
  const forNew=devices.filter(p=>p.native.mode==='unifi');
  const newPeer=forNew.find(p=>p.native.mac===createMac);
  const networks=outputs.length?outputs:(native||[]);
  const listVPNS=networks.filter(n=>n.purpose==='vpn-client');
  const label=id=>outputName(id,networks);
  const related=list.filter(r=>!peers||forPeer(r).some(p=>!mac||mac===p.native.mac));
  const options=Array.from(new Set(related.map(r=>r.network_id).filter(policyId)))
    .filter(id=>networks.some(n=>n._id===id)).map(id=>[id,label(id)]).sort((a,b)=>a[1].localeCompare(b[1]));
  const selectedVia=options.some(([id])=>id===via)?via:'';
  const editable=r=>canEditRoute(r)&&(!peers||(r.target_devices.length===1&&forPeer(r).length===1))&&list.filter(x=>x._id===r._id).length===1;
  const visible=related.filter(r=>(!selectedVia||selectedVia===r.network_id)&&(!status||(status==='on')===r.enabled)&&
    [policyName(r),label(r.network_id),...ruleTargets(r),...ruleSource(r,devices,sourceNames)].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  const available=visible.filter(editable).map(r=>r._id);
  function reset(){choose([]);preview(null);warn('');say('');expand('');destination('');action('vpn')}
  const [stale,conflict]=React.useState(false), latest=React.useRef(null);
  latest.current={list,expanded,ids,review};
  async function read(automatic=false){
    if(running.current)return;
    try{
      running.current=true;wait(true);
      if(!automatic){reset();conflict(false)}
      const current=gatewayRoutes(location.pathname,location.hash,fetch);
      const [rows,exits,sourceData]=await Promise.all([current.list(),current.exits().catch(()=>null),current.sources().catch(()=>null)]);
      const editing=latest.current;
      const protectedIds=[editing.expanded,...editing.ids,...(editing.review?.changes||[]).map(c=>c.before._id)];
      if(automatic&&changedRoutes(editing.list,rows,protectedIds)){
        conflict(true);
        return;
      }
      if(automatic)Promise.resolve().then(onRefresh).catch(()=>{});
      client.current=current;
      if(automatic)warn('');
      conflict(false);
      show(rows);if(exits)setOutputs(exits);if(sourceData)setSources(sourceData);
    }catch(e){
      warn(automatic?'Не удалось обновить политики. Показаны последние данные.':e.message);
      if(!automatic)show([]);
    }finally{wait(false);running.current=false}
  }
  React.useEffect(()=>{read();return whenPolicyVisible(()=>read(true))},[]);
  function inspect(selection=ids,op=operation,to=target){
    try{
      say('');warn('');
      const changes=planRoutes(list,selection,op,to,listVPNS);
      if(!changes.length){say('У выбранных правил уже такие настройки.');return}
      preview({changes,reverting:false});
    }catch(e){warn(e.message)}
  }
  async function create(){
    if(running.current)return;
    try{
      const peer=newPeer;
      const payload=peerRoute(peer,kind,values,exit,kill);
      if(!listVPNS.some(n=>n._id===exit&&n.enabled===true))throw Error('Выберите работающий VPN.');
      if(!window.confirm('Создать объект для '+peer.name+' через '+label(exit)+'? '+(kill?'Kill Switch включён.':'При сбое возможен выход через WAN.')))return;
      running.current=true;wait(true);lock('Создаём объект UniFi…');reset();
      const api=client.current;
      const before=await api.list();
      if(before.some(r=>r.original?.name===payload.name))throw Error('Объект с таким именем уже есть. Проверьте его в UniFi.');
      await api.create(payload);
      const refreshed=await api.list();show(refreshed);
      const field=kind==='DOMAIN'?'domains':'ip_addresses';
      const valid=refreshed.filter(r=>r.original?.name===payload.name&&r.target_devices.length===1&&forPeer(r).includes(peer)&&
        r.enabled&&r.network_id===exit&&r.kill_switch_enabled===kill&&r.matching_target===kind&&
        routeShape(r.original.route[field].values)===routeShape(payload.route[field].values));
      if(valid.length!==1)throw Error('Проверьте новый объект в UniFi перед повторной попыткой.');
      say('Правило создано в UniFi.');openRule(false);type('');restore([]);byPeer(peer.native.mac);filter('');search('');setStatus('');
      await onRefresh()
    }catch(e){warn(e.message)}finally{wait(false);lock('');running.current=false}
  }
  async function commit(){
    if(running.current||!review||stale)return;
    const {changes,reverting}=review;
    const done=[];
    try{
      running.current=true;wait(true);lock('Применяем правила UniFi…');warn('');say('');
      await applyRouteChanges(client.current,changes,entry=>done.unshift(entry));
      say((reverting?'Отменено изменений — ':'Изменено правил — ')+done.length+'.');
    }catch(e){warn('Подтверждено изменений — '+done.length+' из '+changes.length+'. '+e.message)}
    finally{
      if(reverting)restore(changes.slice(done.length));else if(done.length)restore(done);
      preview(null);choose([]);expand('');setBulk(false);destination('');
      try{show(await client.current.list());await onRefresh()}catch(e){show([]);warn('Проверьте результат в UniFi и обновите список.')}
      lock('');wait(false);running.current=false
    }
  }
  const btn=(title,fn,disabled=false,variant='default')=>h(NativeButton,{type:'button',variant,onClick:fn,disabled:busy||disabled},title);
  const select=(title,value,set,pairs)=>h('label',{className:'pr-field'},h('span',null,title),
    h('select',{value,disabled:busy||!!review,onChange:e=>set(e.target.value)},pairs.map(([v,t])=>h('option',{key:v,value:v},t))));
  const cb=(title,checked,set,off)=>h('input',{type:'checkbox','aria-label':title,checked,disabled:off||busy||!!review,onChange:e=>set(e.target.checked)});
  const renderValue=(key,v)=>key==='network_id'?label(v):(v?'Включено':'Выключено');
  const names={network_id:'Выход',enabled:'Правило',kill_switch_enabled:'Kill Switch'};
  const vpnChoices=listVPNS.filter(n=>n.enabled===true).map(n=>[n._id,label(n._id)]);
  const routeURL='/network/'+(client.current?.site||'default')+'/settings/';
  const objectLink=id=>routeURL+'objects'+(id?'/'+encodeURIComponent(id):'');
  const official=(row,title)=>h('a',{className:'pr-link',href:row?.original?objectLink(row.original.id):
    policyPath||routeURL+'policy-table?preset=policy-based-routes'},title,icon('external'));
  const glyphs={
    find:'M7 2a5 5 0 1 0 0 10 5 5 0 1 0 0-10m4 9 3.5 3.5',
    filters:'M2 5h4m3 0h5M2 11h7m3 0h2M6 3.5h3v3H6zM9 9.5h3v3H9z',
    refresh:'M14 7a6 6 0 1 0-1.6 5M14 3v4h-4',
    box:'M8 1 14 4.5v7L8 15l-6-3.5v-7zM2 4.5 8 8l6-3.5M8 8v7',
    route:'M3 11V5a2 2 0 0 1 4 0v6a3 3 0 0 0 6 0V3m-2 2 2-2 2 2M1 12h4',
    plus:'M3 1.5h10A1.5 1.5 0 0 1 14.5 3v10a1.5 1.5 0 0 1-1.5 1.5H3A1.5 1.5 0 0 1 1.5 13V3A1.5 1.5 0 0 1 3 1.5M4.6 8h6.8M8 4.6v6.8',
    minus:'M3 1.5h10A1.5 1.5 0 0 1 14.5 3v10a1.5 1.5 0 0 1-1.5 1.5H3A1.5 1.5 0 0 1 1.5 13V3A1.5 1.5 0 0 1 3 1.5M4.6 8h6.8',
    pause:'M6 5v6M10 5v6M8 1a7 7 0 1 1 0 14A7 7 0 1 1 8 1',
    external:'M8 2h6v6m0-6-8 8m-1-7H2v11h11v-3',
    check:'M2.5 8.5 6 12 13.5 4',close:'M4 4l8 8m0-8-8 8'
  };
  function icon(key){return h('svg',{'aria-hidden':true,viewBox:'0 0 16 16',width:16,height:16,fill:'none',stroke:'currentColor',strokeWidth:1.2,strokeLinecap:'round',strokeLinejoin:'round'},h('path',{d:glyphs[key]}))}
  function tool(name,key,onClick,pressed,disabled=false){
    return h('button',{type:'button',className:'pr-tool',title:name,'aria-label':name,'aria-pressed':pressed,
      disabled:disabled||busy,onClick},icon(key))
  }
  const compact=items=>items[0]+(items.length>1?' +'+(items.length-1):'');
  const summary=items=>h('span',{className:'pr-ellipsis',title:items.join(', ')},compact(items));
  const optionsCount=[mac,selectedVia,status].filter(Boolean).length;
  function clear(){reset();search('');filter('');byPeer('');setStatus('')}
  function selectOne(id,yes){choose(yes?[...ids,id]:ids.filter(k=>k!==id))}
  function toggle(r){
    if(busy||review)return;
    if(bulk){if(editable(r))selectOne(r._id,!ids.includes(r._id));return}
    const wasOpen=expanded===r._id;
    reset();if(!wasOpen)expand(r._id);
  }
  function beginCreate(){
    reset();setBulk(false);setFilters(false);scope('DOMAIN');guard(true);pick('');type('');
    createFor(peer?.native.mode==='unifi'?mac:forNew.length===1?forNew[0].native.mac:'');openRule(true)
  }
  const filtersBody=h('div',{className:'pr-criteria'},
    peers&&select('Устройство',mac,v=>{byPeer(v);filter('');reset()},[['','Все устройства'],...devices.map(p=>[p.native.mac,p.name])]),
    select('Текущий выход',selectedVia,v=>{filter(v);reset()},[['','Все выходы'],...options]),
    select('Состояние',status,v=>{setStatus(v);reset()},[['','Все правила'],['on','Включено'],['off','Выключено']]),
    !!(query||optionsCount)&&h('button',{type:'button',className:'pr-link',disabled:busy,onClick:clear},'Сбросить'));
  const filterBar=h('aside',{className:'pr-filters'+(filters?' pr-open':'')},
    h('div',{className:'pr-tools'},
      h('label',{className:'pr-search'},icon('find'),h('input',{value:query,placeholder:'Поиск политик','aria-label':'Поиск политик',type:'search',
        disabled:busy,onChange:e=>{search(e.target.value);reset()}})),
      tool('Фильтры','filters',()=>setFilters(!filters),filters||!!optionsCount),
      tool('Обновить','refresh',()=>read()),
      peers&&!!forNew.length&&client.current?.objects&&h('button',{className:'pr-create',type:'button',disabled:busy,onClick:beginCreate},'Создать правило')),
    filtersBody);
  const empty=!visible.length&&!busy&&!error&&h('div',{className:'pr-empty'},
    peers&&!devices.length?'Для индивидуальных правил включите сеть AWG в настройках сервера и добавьте устройство.':
    (optionsCount||query)?'Подходящих правил нет.':'Здесь появятся политики маршрутизации UniFi.',
    !!(optionsCount||query)&&btn('Сбросить фильтры',clear));
  function details(r,from,to){
    const multi=r.original?.secure?.enabled||r.original?.qos?.enabled;
    const restricted=forPeer(r).some(p=>p.native.mode==='vpn');
    return h('div',{className:'pr-detail'},
      h('div',{className:'pr-between'},h('strong',null,policyName(r)),official(r,'Открыть в UniFi')),
      h('div',{className:'pr-meta'},['Источник',from.join(', '),'Назначение',to.join(', '),'Выход',label(r.network_id),'Состояние',
        r.enabled?'Включено':r.original?.enabled===false?'На паузе':'Выключено'].map((cell,j)=>h(j%2?'span':'span',{key:j},cell))),
      restricted&&h('p',{className:'awg-muted'},'Это устройство может выходить в интернет только через VPN.'),
      !editable(r)?h('p',{className:'awg-muted'},'Изменить это правило можно в UniFi.'):
        h(React.Fragment,null,
          h('div',{className:'pr-control'},select('Новый выход',target,destination,[['','Выберите VPN'],...vpnChoices]),
            btn('Сменить VPN',()=>inspect([r._id],'vpn'),!target||target===r.network_id)),
          h('div',{className:'pr-between'},h('label',{className:'pr-check'},
            cb('Kill Switch',r.kill_switch_enabled,v=>inspect([r._id],v?'protect':'unprotect'),false),'Kill Switch'),
            multi?h('span',{className:'awg-muted'},'Пауза в Objects'):btn(r.enabled?'Приостановить':'Включить',()=>inspect([r._id],r.enabled?'off':'on')))))
  }
  function row(r,index){
    const from=ruleSource(r,devices,sourceNames),to=ruleTargets(r),title=policyName(r),opened=expanded===r._id;
    const enabled=r.enabled, selected=ids.includes(r._id), viaName=label(r.network_id);
    const statusText=enabled?'Включено':r.original?.enabled===false?'На паузе':'Выключено';
    return h(React.Fragment,{key:r._id+'-'+index},
      h('tr',{className:'pr-item'+(!enabled?' pr-paused':'')+(opened||selected?' pr-chosen':''),onClick:()=>toggle(r)},
        h('td',null,bulk?h('span',{className:'pr-check',onClick:e=>e.stopPropagation()},cb(title,selected,yes=>selectOne(r._id,yes),!editable(r))):
          h('button',{className:'pr-expand',type:'button','aria-label':title+' · '+statusText,'aria-expanded':opened,disabled:busy},icon(opened?'minus':'plus'))),
        h('td',null,h('div',{className:'pr-name',title:title+' · '+statusText},
          icon(enabled?(r.original?'box':'route'):'pause'),h('span',{className:'pr-ellipsis'},title))),
        h('td',{className:'pr-source'},summary(from)),h('td',{className:'pr-target'},summary(to)),
        h('td',null,h('span',{title:viaName,className:'pr-ellipsis'},viaName.replace(/ · WAN\d*$/i,''))),
        h('td',{title:r.kill_switch_enabled?'Kill Switch включён':'Kill Switch выключен','aria-label':r.kill_switch_enabled?'Kill Switch включён':'Kill Switch выключен'},
          r.kill_switch_enabled?icon('check'):'—')),
      opened&&h('tr',null,h('td',{className:'pr-inside',colSpan:6},details(r,from,to))));
  }
  const toggleBulk=()=>{reset();setBulk(!bulk)};
  const table=h('div',{className:'pr-list'},
    visible.length>0&&h('table',{'aria-label':'Политики маршрутизации UniFi'},
      h('thead',null,h('tr',null,
        h('th',null,bulk&&cb('Все видимые',!!available.length&&available.every(id=>ids.includes(id)),yes=>choose(yes?available:[]),!available.length)),
        h('th',null,'Название'),h('th',{className:'pr-source'},'Источник'),h('th',{className:'pr-target'},'Назначение'),h('th',null,'Выход'),h('th',null,'Kill Switch'))),
      h('tbody',null,visible.map(row))),
    empty,
    h('div',{className:'pr-links'},
      !!available.length&&h('button',{className:'pr-link',type:'button',disabled:busy,onClick:toggleBulk},bulk?'Готово':'Управлять'),
      official(null,'Policy Table'),client.current?.objects&&h('a',{className:'pr-link',href:objectLink()},'Objects',icon('external')),
      !!undo.length&&btn('Отменить изменения',()=>preview({changes:undo,reverting:true}))),
    bulk&&ids.length>0&&h('div',{className:'pr-bulk'},
      select('Выбрано правил · '+ids.length,operation,action,[['vpn','Сменить VPN'],['on','Включить'],['off','Приостановить'],['protect','Включить Kill Switch'],['unprotect','Выключить Kill Switch']]),
      operation==='vpn'&&select('Новый выход',target,destination,[['','Выберите VPN'],...vpnChoices]),
      btn('Проверить',()=>inspect(),operation==='vpn'&&!target,'primary')));
  const content=newRule?h('div',{className:'pr-form'},
      h('div',{className:'pr-between'},h('strong',null,'Новое правило'),tool('Закрыть','close',()=>openRule(false))),
      select('Устройство',createMac,createFor,[['','Выберите устройство'],...forNew.map(p=>[p.native.mac,p.name])]),
      select('Назначение',kind,v=>{scope(v);type('')},[['DOMAIN','Домен'],['IP','IP или подсеть']]),
      h('label',{className:'pr-field'},h('span',null,kind==='DOMAIN'?'Домены через запятую':'Адреса через запятую'),
        h('input',{type:'text',value:values,disabled:busy,placeholder:kind==='IP'?'1.1.1.1, 8.8.8.0/24':'example.org',onChange:e=>type(e.target.value)})),
      select('Выход',exit,pick,[['','Выберите VPN'],...vpnChoices]),
      h('label',{className:'pr-check'},cb('Kill Switch',kill,guard,false),'Kill Switch'),
      h('p',{className:'awg-muted'},(kind==='DOMAIN'?'Для доменов нужен DNS шлюза. ':'')+'Остальной трафик идёт по правилам UniFi.'),
      h('div',{className:'awg-actions'},btn('Отмена',()=>openRule(false)),btn('Создать',create,!exit||!values.trim()||!newPeer,'primary'))):
    review?h('div',{className:'pr-form'},
      h('strong',null,review.reverting?'Отменить изменения?':'Проверьте изменения'),
      review.changes.map(({before,after,key})=>h('div',{key:before._id},h('strong',null,policyName(before)),h('p',null,names[key]+' · '+renderValue(key,before[key])+' → '+renderValue(key,after[key])))),
      review.changes.some(c=>c.after.enabled===false||!c.after.kill_switch_enabled)&&h('p',{className:'awg-muted'},'При отключении правила или Kill Switch трафик может выйти напрямую.'),
      h('div',{className:'awg-actions'},btn('Назад',()=>preview(null)),btn('Применить',commit,stale,'primary'))):
    h('div',{className:'pr-layout'},filterBar,table);
  return h('section',{className:'awg-rules','aria-busy':busy},
    h('style',null,policyCSS()),
    stale&&h('div',{role:'alert',className:'awg-notice'},
      'Выбранное правило изменилось в UniFi. Обновите список, чтобы сбросить выбор и увидеть изменения. ',
      btn('Обновить список',()=>read())),
    error&&h('p',{className:'awg-error',role:'alert'},error), info&&h('p',{className:'awg-notice',role:'status'},info),
    busy&&!list.length&&h('p',{role:'status'},'Загрузка политик…'),content)
}
function policyCSS(){return `
[data-awg-panel] .awg-rules{container:awg-policy / inline-size;font:400 13px/16px Inter,"UI Sans",Lato,Arial,sans-serif;--pr-line:color-mix(in srgb,currentColor 10%,transparent);--pr-hot:color-mix(in srgb,currentColor 6%,transparent);margin-top:-6px}
.awg-rules .pr-tools,.awg-rules .pr-control,.awg-rules .pr-links,.awg-rules .pr-between,.awg-rules .pr-name,.awg-rules .pr-check,.awg-rules .pr-link{display:flex;align-items:center;gap:8px;min-width:0}
.awg-rules .pr-between{justify-content:space-between;flex-wrap:wrap}
.awg-rules svg{display:block;flex-shrink:0}
.awg-rules .pr-field{display:flex;flex-direction:column;gap:6px;min-width:0;flex:1}
.awg-rules .pr-field>span{font-size:12px;font-weight:500}
[data-awg-panel] .awg-rules .pr-field select,.awg-rules .pr-field input,.awg-rules .pr-search{width:100%;border:1px solid transparent;min-height:32px;padding:0 8px;color:inherit;background:var(--awg-panel);border-radius:4px;font:inherit}
.awg-rules .pr-search{display:flex;flex:1;align-items:center;gap:8px;min-width:86px;color:var(--awg-secondary)}
.awg-rules .pr-search input{border:0;outline:0;background:none;color:inherit;width:100%;min-width:0;font:inherit;padding:0}
.awg-rules .pr-search:focus-within{border-color:var(--awg-blue);color:inherit}
.awg-rules .pr-search input::placeholder{color:inherit;opacity:.72}
.awg-rules .pr-expand,.awg-rules .pr-link,.awg-rules .pr-tool,.awg-rules .pr-create{font:inherit;background:none;border:0;cursor:pointer;padding:0;color:inherit;white-space:nowrap}
.awg-rules .pr-link,.awg-rules .pr-create{color:var(--awg-blue);text-decoration:none;gap:5px}
.awg-rules .pr-link:hover{text-decoration:underline}
.awg-rules .pr-link svg{width:12px;height:12px}
.awg-rules .pr-tool,.awg-rules .pr-create{border:1px solid var(--awg-border);height:32px;border-radius:4px;display:grid;place-items:center;min-width:32px}
.awg-rules .pr-create{border-color:currentColor;padding:0 12px}
.awg-rules .pr-tool:hover,.awg-rules .pr-tool[aria-pressed=true],.awg-rules .pr-create:hover{color:var(--awg-blue);border-color:currentColor;background:var(--pr-hot)}
.awg-rules .pr-criteria,.awg-rules .pr-bulk{display:flex;gap:12px;align-items:end;flex-wrap:wrap;padding:12px 0}
.awg-rules .pr-criteria .pr-field,.awg-rules .pr-bulk .pr-field{flex:1 1 124px}
.awg-rules .pr-criteria .pr-link{height:32px}
.awg-rules .pr-bulk{position:sticky;bottom:0;background:var(--awg-bg);border-top:1px solid var(--pr-line)}
.awg-rules .pr-filters:not(.pr-open) .pr-criteria{display:none}
.awg-rules .pr-layout{display:grid;grid-template-columns:minmax(0,1fr);gap:10px}
.awg-rules .pr-list{min-width:0}
[data-awg-panel] .awg-rules table{table-layout:fixed;border-collapse:collapse;font:inherit}
[data-awg-panel] .awg-rules table :is(td,th){height:33px;padding:0 8px;font:inherit;text-align:left;opacity:1;border:0;border-bottom:1px solid var(--pr-line);white-space:nowrap;vertical-align:middle}
[data-awg-panel] .awg-rules table th{height:32px;font-weight:600}
[data-awg-panel] .awg-rules table :is(td,th):first-child{width:24px;padding-left:0}
[data-awg-panel] .awg-rules table :is(td,th):last-child{width:77px;text-align:right;padding-right:0}
[data-awg-panel] .awg-rules table td:last-child>svg{margin:0 22px 0 auto;color:var(--awg-blue)}
.awg-rules .pr-item{cursor:pointer}
.awg-rules .pr-item:hover{background:var(--pr-hot)}
.awg-rules .pr-ellipsis{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:block;min-width:0}
.awg-rules .pr-name{gap:6px}
.awg-rules .pr-name svg{width:15px;height:15px}
.awg-rules .pr-paused{color:var(--awg-secondary)}
.awg-rules .pr-paused .pr-name svg{color:var(--awg-orange)}
.awg-rules .pr-chosen{background:color-mix(in srgb,var(--awg-blue) 10%,transparent)}
.awg-rules .pr-expand{display:block;opacity:.55}
.awg-rules .pr-item:hover .pr-expand,.awg-rules .pr-chosen .pr-expand{color:var(--awg-blue);opacity:1}
[data-awg-panel] .awg-rules table td.pr-inside{padding:0;text-align:left;white-space:normal}
.awg-rules .pr-detail,.awg-rules .pr-form{display:grid;grid-template-columns:minmax(0,1fr);gap:15px;background:var(--awg-panel);border-radius:7px;overflow-wrap:anywhere;padding:16px;margin:8px 0}
.awg-rules .pr-form{max-width:492px;margin:0 auto}
.awg-rules .pr-detail .pr-field select,.awg-rules .pr-form .pr-field select,.awg-rules .pr-form .pr-field input{background:var(--awg-bg)}
.awg-rules .pr-meta{display:grid;grid-template-columns:auto minmax(0,1fr);gap:7px 18px;max-height:200px;overflow:auto}
.awg-rules .pr-meta span:nth-child(odd){color:var(--awg-secondary)}
.awg-rules .pr-control{align-items:flex-end}
.awg-rules .pr-links{flex-wrap:wrap;gap:18px;margin:14px 0}
.awg-rules .pr-empty{display:flex;flex-direction:column;gap:12px;align-items:center;padding:32px 10px;text-align:center;color:var(--awg-secondary)}
.awg-rules .pr-check{cursor:pointer}
[data-awg-panel] .awg-rules input[type=checkbox]{appearance:none;display:grid;place-items:center;border:1px solid var(--awg-neutral);background:none;border-radius:4px;cursor:pointer}
[data-awg-panel] .awg-rules input[type=checkbox]:checked{background:var(--awg-blue);border-color:transparent}
.awg-rules input[type=checkbox]:checked:after{content:'';border:solid white;border-width:0 1.5px 1.5px 0;width:5px;height:9px;transform:translateY(-1px) rotate(45deg)}
.awg-rules :disabled{cursor:default;opacity:.5}
@container awg-policy (width >= 860px){
 .awg-rules .pr-layout{grid-template-columns:202px minmax(0,1fr);gap:16px}
 .awg-rules .pr-filters{border-right:1px solid var(--pr-line);padding-right:14px}
 .awg-rules .pr-tools{flex-wrap:wrap}
 .awg-rules .pr-tool[aria-label="Фильтры"]{display:none}
 .awg-rules .pr-create{width:100%}
 .awg-rules .pr-filters .pr-criteria,.awg-rules .pr-filters:not(.pr-open) .pr-criteria{display:grid;grid-template-columns:1fr;gap:16px}
}
@container awg-policy (width < 516px){.awg-rules .pr-target{display:none}}
@container awg-policy (width < 420px){.awg-rules .pr-source{display:none}.awg-rules .pr-tools{flex-wrap:wrap}.awg-rules .pr-create{width:100%}}
`}
