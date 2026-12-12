"use strict";
i.d(t,{A:()=>Settings,nativeRequest:()=>nativeRequest});
const React=i(602086),h=React.createElement,Button=i(997872).A,Input=i(206725).A;

async function nativeResponse(response){
 const code=response.status;
 if(code===401)throw Error('Сессия UniFi истекла. Войдите в консоль ещё раз (HTTP 401).');
 const json=await response.json().catch(()=>null);
 if(!response.ok){
  if(typeof json?.error==='string')throw Error(json.error+' (HTTP '+code+').');
  if(code===403)throw Error('UniFi отклонила запрос. Проверьте права администратора и обновите страницу (HTTP 403).');
  if(code===404)throw Error('Маршрут API панели не найден (HTTP 404).');
  if([502,503,504].includes(code))throw Error('Шлюз не получил ответ от службы AmneziaWG (HTTP '+code+').');
  throw Error('Запрос к панели не выполнен (HTTP '+code+').');
 }
 if(!json||typeof json!=='object')throw Error('По адресу API панели получен неожиданный ответ (HTTP '+code+').');
 return json;
}

async function nativeRequest(path,data){
 const base='/proxy/network/awg-native/';
 const settings=path.startsWith('panel/'),server=path.startsWith('server/');
 const updates=path.startsWith('panel/updates');
 const state=await fetch(base+(updates?'panel/updates':path==='health'?'health':settings?'panel/state':server?(data===undefined?'panel/server-state':'server/state'):'state'),{credentials:'same-origin',cache:'no-store'});
 const snapshot=await nativeResponse(state);
 if(updates?!snapshot.current:path==='health'?!snapshot.settings:!Array.isArray(settings?snapshot.allow:snapshot.connections))throw Error('UniFi вернула неожиданный ответ на запрос состояния панели.');
 if(data===undefined){
  if(server)snapshot.observed_at=Date.parse(state.headers.get('Date'))/1000;
  return snapshot;
 }
 const token=state.headers.get('X-CSRF-Token');
 if(!token)throw Error('UniFi не вернула CSRF-токен. Обновите страницу и повторите действие.');
 const result=await fetch(base+path,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':token},body:JSON.stringify(data)});
 return nativeResponse(result);
}
function CheckSettings(){
 const [values,set]=React.useState(null), [defaults,reset]=React.useState(null);
 const [busy,lock]=React.useState(false), [error,fail]=React.useState(''), [saved,done]=React.useState(false);
 React.useEffect(()=>{let alive=true;nativeRequest('health').then(data=>{
   if(alive){reset(data.defaults);set(data.settings)}
 }).catch(e=>{if(alive)fail(e.message)});return()=>{alive=false}},[]);
 const edit=data=>{done(false);fail('');set(data)};
 const input=(key,label,type='text')=>h(Input,{label,variant:'secondary',type,width:'100%',value:String(values[key]),
   disabled:busy,autoComplete:'off',onChange:e=>edit({...values,[key]:e.target?.value??e})});
 async function save(){
   lock(true);done(false);fail('');
   try{
     const data={...values,primary:values.primary.trim(),secondary:values.secondary.trim()};
     for(const key of ['interval','failures','successes'])data[key]=Number(values[key]);
     set(await nativeRequest('health',data));done(true)
   }catch(e){fail(e.message)}finally{lock(false)}
 }
 return h('section',{className:'awg-section',style:{maxWidth:760}},
   h('h3',null,'Проверка связи'),
   h('p',{className:'awg-muted'},'Каждое подключение проверяется отдельно. Если первый сайт не ответил, проверим второй через тот же VPN.'),
   values&&h(React.Fragment,null,
     h('div',{className:'awg-access-fields'},input('primary','Основной адрес HTTPS'),input('secondary','Резервный адрес · необязательно')),
     h('p',{className:'awg-small'},'Укажите публичный HTTPS-адрес с небольшим ответом 2xx. Для доменных имён используется DNS роутера. Для отображения IP нужен ответ в формате Cloudflare Trace.'),
     h('div',{className:'awg-access-fields'},input('interval','Интервал, с · 5–300','number'),input('failures','Ошибок до перехода на резерв · 1–10','number'),input('successes','Успехов до возврата · 1–10','number')),
     h('p',{className:'awg-small'},'Параметры действуют для всех подключений. Автовозврат можно отключить в карточке VPN.'),
     h('div',{className:'awg-actions'},
       h(Button,{type:'button',disabled:busy,onClick:()=>edit(defaults)},'По умолчанию'),
       h(Button,{type:'button',variant:'primary',disabled:busy,onClick:save},busy?'Сохранение…':'Сохранить проверку'))),
   error&&h('p',{className:'awg-error',role:'alert'},error),
   saved&&h('p',{role:'status'},'Параметры сохранены. Новые проверки запущены.'))
}
function Settings({client=false}={}){
 const[state,setState]=React.useState(null),[form,setForm]=React.useState(null),[error,setError]=React.useState(''),[busy,setBusy]=React.useState(false),[saved,setSaved]=React.useState(false);
 const mounted=React.useRef(true);
 const fields=s=>({...s,sections:s.sections||(s.enabled?['client']:[]),allow:s.allow.join('\n'),password:'',repeat:''});
 const api=data=>nativeRequest('panel/configure',data);
 React.useEffect(()=>{mounted.current=true;api().then(s=>{if(mounted.current){setState(s);setForm(fields(s))}}).catch(e=>setError(e.message));return()=>{mounted.current=false}},[]);
 const edit=(key,value)=>{setForm(f=>({...f,[key]:value}));setSaved(false);setError('')};
 const visible=(id,checked)=>{
  const sections=checked?[...new Set([...form.sections,id])]:form.sections.filter(x=>x!==id);
  setForm(f=>({...f,sections,enabled:sections.length>0}));setSaved(false);setError('');
 };
 async function save(){
  if(form.enabled&&form.password!==form.repeat){setError('Пароли не совпадают');return}
  setBusy(true);setSaved(false);setError('');
  try{const s=await api({...form,allow:form.allow.split(/[\s,;]+/).filter(Boolean)});setState(s);setForm(fields(s));setSaved(true)}catch(e){setError(e.message)}finally{setBusy(false)}
 }
 const input=(key,label,type='text',placeholder='')=>h(Input,{label,type,placeholder,value:String(form[key]),variant:'secondary',width:'100%',disabled:busy,autoComplete:type==='password'?'new-password':'off',onChange:e=>edit(key,e.target.value)});
 if(!form)return h('p',{className:'awg-muted'},error||'Загрузка настроек…');
 return h('div',{className:'awg-access',style:{maxWidth:760}},
  h('style',null,'[data-awg-panel] .awg-access textarea{font:inherit;width:100%;min-height:100px;padding:10px;border:1px solid var(--awg-border);border-radius:5px;background:var(--awg-bg);color:inherit}[data-awg-panel] .awg-access-fields{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:20px}@media(max-width:900px){[data-awg-panel] .awg-access-fields{grid-template-columns:1fr}}'),
  client&&h(CheckSettings),
  h('h3',null,'Доступ из интернета'),h('p',{className:'awg-muted'},'Отдельный HTTPS-адрес для управления AmneziaWG. Вход — по паролю панели.'),
  ['client','server'].map(id=>h('label',{className:'awg-check',key:id},h('input',{type:'checkbox',checked:form.sections.includes(id),disabled:busy,onChange:e=>visible(id,e.target.checked)}),'Внешний доступ к панели '+(id==='client'?'Client':'Server'))),
  form.enabled&&h('section',{className:'awg-section',style:{marginTop:20}},
   input('port','Порт HTTPS'),
   h('div',{className:'awg-access-fields'},input('password',state.has_password?'Новый пароль · необязательно':'Пароль панели','password',state.has_password?'Оставьте пустым, чтобы сохранить':'Не менее 12 символов'),input('repeat','Повторите пароль','password')),
   h('div',{className:'awg-field'},h('label',null,h('span',{className:'awg-label'},'Кто может подключаться'),h('select',{value:form.allow_any?'any':'list',disabled:busy,onChange:e=>edit('allow_any',e.target.value==='any')},h('option',{value:'list'},'Только указанные IP и подсети'),h('option',{value:'any'},'Любой IP · вход по паролю')))),
   !form.allow_any&&h('div',{className:'awg-field'},h('label',null,h('span',{className:'awg-label'},'Разрешённые внешние IPv4-адреса или подсети'),h('textarea',{value:form.allow,disabled:busy,onChange:e=>edit('allow',e.target.value),placeholder:'203.0.113.10\n198.51.100.0/24'})),h('p',{className:'awg-small'},'По одному в строке. Укажите внешний IP устройства, с которого будете заходить. Ограничение действует и при проверке этого адреса из локальной сети.')),
   form.allow_any&&h('p',{className:'awg-small'},'Страница входа будет доступна с любого IPv4-адреса. Используйте уникальный пароль.')),
  (error||state.error)&&h('p',{className:'awg-error',role:'alert',style:{marginTop:16}},error||state.error),
  saved&&h('p',{className:'awg-notice',role:'status'},state.enabled?'Внешний доступ включён. Все прежние сеансы внешней панели завершены.':'Внешний доступ выключен. Порт закрыт.'),
  h('div',{className:'awg-actions'},h(Button,{variant:'primary',type:'button',disabled:busy,onClick:save},busy?'Применяем…':'Сохранить')),
  state.enabled&&h('section',{className:'awg-section',style:{marginTop:24}},h('h3',null,state.running?'Панель доступна по адресу':'Ожидание запуска'),
   state.addresses.filter(a=>a.public).map(a=>h('p',{key:a.ip,style:{marginBottom:8}},h('a',{href:'https://'+a.ip+':'+state.port+'/',target:'_blank',rel:'noopener noreferrer',className:'awg-file'},'https://'+a.ip+':'+state.port+'/'))),
   !state.addresses.some(a=>a.public)&&h('p',{className:'awg-small'},'На роутере не найден публичный IPv4. Если он находится за другим роутером, потребуется проброс выбранного TCP-порта; при CGNAT прямой доступ не работает.'),
   h('p',{className:'awg-small'},'Используется собственный сертификат панели: браузер покажет предупреждение о доверии. Перед первым входом сверяйте отпечаток. При изменении внешнего IP адрес панели также изменится.'),
   h('details',null,h('summary',null,'Сертификат и проверка из локальной сети'),h('p',{className:'awg-small',style:{overflowWrap:'anywhere'}},'SHA-256: '+state.fingerprint),state.addresses.filter(a=>a.interface.startsWith('br')).map(a=>h('p',{className:'awg-small',key:a.ip},'https://'+a.ip+':'+state.port+'/')))),
  h('p',{className:'awg-small',style:{marginTop:18}},'Настройки внешнего доступа меняются только здесь, в локальном интерфейсе UniFi. При удалении панели её внешний порт и правила доступа тоже удаляются.')
 );
}
