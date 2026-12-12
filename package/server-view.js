/* Mounted by the local UniFi component and the authenticated HTTPS panel. */
function measureServerTraffic(previous, state, at) {
  const result={at,counters:null,received:null,sent:null,received_bps:null,sent_bps:null};
  if (at===null || !state?.enabled || !state.running || !Array.isArray(state.peers)) return result;
  const counters=new Map();
  let received=0, sent=0;
  for (const peer of state.peers) {
    if (![peer.received,peer.sent].every(n=>Number.isSafeInteger(n) && n>=0)) return result;
    counters.set(peer.id,peer);
    received+=peer.received;
    sent+=peer.sent;
  }
  Object.assign(result,{counters,received,sent});
  const elapsed=at-previous?.at;
  if (!previous?.counters || elapsed<250 || elapsed>=15000 || counters.size!==previous.counters.size) return result;
  let rx=0, tx=0;
  for (const [id,peer] of counters) {
    const last=previous.counters.get(id);
    if (!last || peer.received<last.received || peer.sent<last.sent) return result;
    rx+=peer.received-last.received;
    tx+=peer.sent-last.sent;
  }
  result.received_bps=rx*8000/elapsed;
  result.sent_bps=tx*8000/elapsed;
  return result;
}

function serverExitLabel(peer,common){
  const entry=peer.native;
  if(!entry?.mac)return common?'Общий VPN · '+common:'Общий VPN';
  if(entry.mode==='unifi'||entry.exit_status==='rules')return 'По правилам UniFi';
  if(entry.exit_status==='paused')return 'Правило на паузе';
  if(entry.exit_status==='missing')return 'Правило не найдено';
  if(entry.exit_status==='unavailable')return 'VPN недоступен';
  if(entry.exit_name)return entry.exit_name+(entry.exit_status==='disabled'?' · выключен':'');
  return 'VPN · нет данных';
}

function mountAmneziaServer(root, request, options = {}) {
  const pollMs=5000, handshakeWindowSec=180, qrFrameMs=2000;
  const element = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, action, cls) => {
    const b = element('button', text, cls);
    b.type = 'button';
    b.onclick = action;
    return b;
  };
  const field = (label, input) => {
    const node = element('label', undefined, 'as-field');
    node.append(element('span', label), input);
    return node;
  };
  const bytes = n => {
    if (n == null) return '—';
    const units = ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'];
    const index = Math.min(4, Math.floor(Math.log(Math.max(1, n)) / Math.log(1024)));
    return (n / 1024 ** index).toLocaleString('ru', {maximumFractionDigits: 1}) + ' ' + units[index];
  };
  let state, alive = true, busy = false, pending = false, revision = 0;
  let sampledAt=null, qrTimer=null, traffic=null;
  const shell = element('section', undefined, 'as-shell');
  const heading = element('header', undefined, 'as-heading');
  const actions = element('div', undefined, 'as-actions');
  heading.append(element('h2', 'AmneziaWG Server'), actions);
  const error = element('p', '', 'as-error');
  error.setAttribute('role', 'alert');
  const empty = element('div', undefined, 'as-empty awg-empty');
  const card = element('section', undefined, 'card as-card');
  const status = options.statusHost || element('div', undefined, 'as-status');
  const flow = element('div');
  const cardFoot = options.footHost || element('div', undefined, 'card-foot as-card-foot');
  const peers = element('section', undefined, 'as-peers');
  const modal = element('dialog', undefined, 'as-dialog');
  function stopQr() {
    clearInterval(qrTimer);
    qrTimer=null;
  }
  function clearDialog() { stopQr(); modal.replaceChildren(); }
  function closeDialog() { modal.close(); clearDialog(); }
  function inOpenDialog(node) { return alive && modal.open && modal.contains(node); }
  modal.oncancel=stopQr;
  modal.onclose = () => { if (!modal.open) clearDialog(); };
  const overview=element('div'), events=element('ul',undefined,'as-events');
  let eventTab=false;
  const tabs=element('div',undefined,'tabs as-tabs');
  function selectTab(showEvents) {
    eventTab=showEvents;
    overview.hidden=showEvents; events.hidden=!showEvents;
    for (const [index,tab] of [...tabs.children].entries()) {
      const selected=showEvents===(index===1);
      tab.classList.toggle('selected',selected);
      tab.setAttribute('aria-selected',String(selected));
    }
    if(showEvents) renderEvents();
  }
  function renderEvents() {
    events.replaceChildren();
    for(const entry of state?.events || []) {
      const item=element('li'), when=new Date(entry.time*1000), stamp=element('time',when.toLocaleString());
      stamp.dateTime=when.toISOString();
      item.append(stamp,element('span',entry.name+' · '+entry.message));events.append(item);
    }
    if (!events.childElementCount) events.append(element('li','Событий пока нет'));
  }
  if (!options.onToolbar) {
    tabs.setAttribute('role','tablist');tabs.setAttribute('aria-label','AmneziaWG Server');
    for(const [label,isEvents] of [['Сервер',false],['События',true]]) {
      const tab=button(label,()=>selectTab(isEvents));tab.setAttribute('role','tab');tabs.append(tab);
    }
    events.setAttribute('aria-label','События'); selectTab(false); shell.append(heading,tabs);
  }
  shell.append(error,overview);overview.append(empty);
  if (!options.onToolbar) shell.append(events);
  if (!options.statusHost) { card.append(status,flow,cardFoot); overview.append(card); }
  (options.devicesHost || overview).append(peers);
  shell.append(modal);
  root.append(shell);

  function dialog(title) {
    clearDialog();
    const h = element('header', undefined, 'as-heading'), body = element('div');
    const close = button('Закрыть', closeDialog);
    h.append(element('h3', title), close);
    modal.append(h, body);
    if (!modal.open) modal.showModal();
    return body;
  }
  async function poll() {
    if (!alive) return;
    const started=performance.now();
    if (sampledAt!==null && started-sampledAt>=3*pollMs) { sampledAt=null; updateTraffic(); render(); }
    if (busy || pending) return;
    const before = revision;
    pending = true;
    try {
      const next = await request('state');
      if (alive && before === revision) {
        state=next;
        options.onDevices?.(next.peers||[]);
        if(options.onEvents) options.onEvents(state.events || []);
        else if(eventTab) renderEvents();
        sampledAt=performance.now()-started<3*pollMs ? started : null;
        updateTraffic();
        error.textContent=state.error || '';
        render();
      }
    } catch (e) {
      if (alive && before===revision) {
        error.textContent=e.message;
        if (sampledAt!==null) { sampledAt=null; updateTraffic(); render(); }
      }
    }
    finally { pending = false; }
  }
  function updateTraffic() {
    traffic=measureServerTraffic(traffic,state,sampledAt);
    const {received_bps,sent_bps}=traffic;
    if (options.onTraffic) options.onTraffic({received_bps,sent_bps});
    if (options.drawTraffic) options.drawTraffic(flow,{received_bps,sent_bps},sampledAt??performance.now());
  }
  async function perform(action, data, onSuccess) {
    if (busy) return;
    busy = true;
    revision++;
    const area = modal.open ? modal : shell;
    const note = element('p', 'Сохранение…', 'as-feedback');
    area.querySelector('.as-feedback')?.remove();
    area.append(note);
    area.setAttribute('aria-busy', 'true');
    try {
      const result = await request(action, data);
      if (!alive) return;
      note.remove();
      onSuccess(result);
      if(result?.warning) alert(result.warning);
    } catch (e) {
      if (alive) { note.textContent = e.message; note.classList.add('as-error'); }
    } finally {
      busy = false;
      area.removeAttribute('aria-busy');
      if (alive) await poll();
    }
  }
  function offerNetwork(reopen) {
    perform('offer',{},offer=>{
      const body=dialog(state.native?'Восстановить сеть AWG Server':'Подключить устройства к UniFi');
      body.append(element('p','Создать отдельную сеть для новых устройств AmneziaWG Server?'),
        element('p',offer.name+' · VLAN '+offer.vlan+' · '+offer.ip_subnet,'as-identity'),
        element('p','DHCP выключен, изоляция сети включена. Выбирайте новые устройства в Objects. Текущие профили продолжат работать как раньше.','as-muted'),
        element('p','Проверьте, что этот VLAN свободен на ваших коммутаторах. Настройка экспериментальная.','as-muted'),
        button('Создать сеть и включить',()=>perform('integrate',{confirm:true,offer},info=>{
          state.native=info;
          state.network_status='ready';
          setTimeout(()=>{if(alive&&inOpenDialog(body))reopen()},0);
        }),'as-primary'));
    })
  }
  function networkInfo(reopen){
    const section=element('section',undefined,'as-network');
    if(state.native && state.network_status==='missing'){
      section.append(element('strong','Сеть AWG Server удалена'),
        element('p','Общий VPN работает без VLAN. Для индивидуальных правил нужна отдельная сеть.','as-muted'));
      if(options.onToolbar)section.append(button('Восстановить сеть',()=>offerNetwork(reopen),'awg-file'));
      else section.append(element('p','Восстановите сеть в локальной панели UniFi.','as-muted'));
    }else if(state.native && ['unknown','changed'].includes(state.network_status)){
      section.append(element('strong',state.network_status==='changed'?'Настройки сети AWG Server изменились':'Не удалось проверить сеть AWG Server'),
        element('p','Проверьте VLAN '+state.native.vlan+', адрес '+state.native.ip_subnet+', изоляцию и отключение DHCP в UniFi.','as-muted'));
    }else if(state.native){
      section.append(element('strong','Устройства UniFi · VLAN '+state.native.vlan),
        element('p','Новые устройства изолированы от LAN и Bonjour. Настройте маршруты во вкладке «Политики» или в Objects.','as-muted'));
    }else if(options.onToolbar){
      section.append(element('strong','Устройства в UniFi'),element('p','Подключите отдельную сеть для политик по устройствам. До этого весь трафик идёт через общий VPN.','as-muted'),
        button('Подключить к UniFi',()=>offerNetwork(reopen),'awg-file'));
    }else section.append(element('p','Сейчас используется общий VPN. Включить интеграцию с Objects можно локально в UniFi.','as-muted'));
    return section;
  }
  function configure() {
    const body = dialog('Настройки сервера'), form = element('form');
    const endpoint = element('input');
    endpoint.required = true;
    endpoint.maxLength = 253;
    endpoint.placeholder = 'vpn.example.org';
    endpoint.value = state.endpoint || state.suggested_endpoint || '';
    const port = element('input');
    port.type = 'number'; port.min = 1024; port.max = 65535; port.required = true; port.value = state.port;
    const primary = element('select');
    primary.required = true;
    for (const exit of state.connections) {
      const opt = element('option', exit.name); opt.value = exit.id; primary.append(opt);
    }
    if (state.primary) primary.value = state.primary;
    const enabled = element('input');
    enabled.type = 'checkbox'; enabled.checked = state.enabled;
    const enabledLabel = element('label', undefined, 'as-check');
    enabledLabel.append(enabled, document.createTextNode('Включить сервер и открыть UDP-порт'));
    const lan=element('input'),bonjour=element('input');
    lan.type=bonjour.type='checkbox';lan.checked=!!state.lan_access;bonjour.checked=!!state.bonjour;
    const lanLabel=element('label',undefined,'as-check'),bonjourLabel=element('label',undefined,'as-check');
    lanLabel.append(lan,document.createTextNode('Доступ VPN-устройств к LAN и VLAN'));
    bonjourLabel.append(bonjour,document.createTextNode('Обнаружение AirPlay и принтеров (Bonjour)'));
    const bonjourHint=element('p','После включения обновите профиль на телефоне. Обнаружение зависит от поддержки multicast приложением VPN.','as-muted');
    function showDiscovery() {
      if (!lan.checked) bonjour.checked=false;
      bonjourLabel.hidden=!lan.checked;
      bonjourHint.hidden=!bonjour.checked;
    }
    lan.onchange=bonjour.onchange=showDiscovery;showDiscovery();
    const footer = element('div', undefined, 'as-actions');
    const save = element('button', 'Сохранить', 'as-primary');
    if (!state.connections.length) {
      body.append(element('p', 'Сначала добавьте выход в AmneziaWG Client.'));
      save.disabled = true;
    }
    if (state.configured) footer.append(button('Удалить сервер', () => {
      if (confirm('Удалить сервер и отозвать профили всех его устройств?')) {
        perform('delete', {confirm: true}, closeDialog);
      }
    }, 'as-danger'));
    footer.append(save);
    form.append(field('Внешний IPv4 или DNS-имя', endpoint), field('Порт UDP', port),
      element('p', 'Если перед UniFi стоит ещё один роутер с NAT, перенаправьте на нём выбранный UDP-порт на UniFi.', 'as-muted'),
      field('Основное подключение AmneziaWG Client', primary),
      element('p', 'Общий выход для обычных профилей. Для устройств UniFi маршрут задаётся в Objects.', 'as-muted'),
      enabledLabel,lanLabel,element('p','Разрешает устройствам без интеграции с UniFi обращаться по IPv4 к устройствам в локальных сетях этого шлюза. Действуют правила межсетевого экрана UniFi.','as-muted'),
      bonjourLabel,bonjourHint,footer);
    form.onsubmit = e => {
      e.preventDefault();
      perform('configure', {endpoint: endpoint.value, port: Number(port.value), primary: primary.value,
        enabled: enabled.checked, lan_access:lan.checked, bonjour:bonjour.checked}, closeDialog);
    };
    if(state.configured)body.append(networkInfo(configure));
    body.append(form);
  }
  function addDevice(initialName='',initialMode='') {
    if (busy || !state?.configured) return;
    const body = dialog('Добавить устройство'), form = element('form');
    const name = element('input'); name.required = true; name.maxLength = 64; name.placeholder = 'Например, iPhone';
    const submit = element('button', 'Создать профиль', 'as-primary');
    name.value=typeof initialName==='string'?initialName:'';
    form.append(field('Имя устройства', name));
    const mode=element('select'),client=element('select'),hint=element('p','','as-muted');
    const integrated=state.native && !['missing','unknown','changed'].includes(state.network_status);
    if(integrated){
      for(const [id,title] of [['vpn','Весь трафик через VPN'],['unifi','По правилам UniFi'],['common','Общий VPN сервера']]){
        const opt=element('option',title);opt.value=id;mode.append(opt)
      }
      if(initialMode)mode.value=initialMode;
      for(const c of state.connections){
        const opt=element('option',c.name+(c.id===state.primary?' · основной':'')+(c.enabled===false?' · выключено':''));
        opt.value=c.id;opt.disabled=c.enabled===false;client.append(opt)
      }
      if(state.primary)client.value=state.primary;
      const dest=field('Подключение AmneziaWG Client',client);
      const detail=element('p','','as-muted');
      const update=()=>{
        const all=mode.value==='vpn';
        dest.hidden=!all;client.disabled=!all;
        submit.disabled=all&&(!client.value||client.selectedOptions[0]?.disabled);
        detail.textContent=mode.value==='common'?'Действуют настройки доступа к LAN и Bonjour самого сервера.':
          'Устройство получит отдельный адрес UniFi без доступа к LAN и Bonjour.'+(all?'':' DNS идёт через шлюз. Для правил по доменам выключите DNS over HTTPS.');
        if(mode.value==='common'){
          hint.textContent='Весь трафик через '+(state.connections.find(c=>c.id===state.primary)?.name||'основной VPN')+' и его резерв. Отдельное правило в Objects не создаётся.';
          return;
        }
        hint.textContent=all?'В Objects появится правило для всего трафика с Kill Switch. При сбое используется резерв выбранного подключения. Прямой выход на WAN закрыт.':
          'Правила задаёт роутер. Если подходящих правил нет, устройство сможет выйти в интернет напрямую.';
      };
      mode.onchange=client.onchange=update;
      form.append(field('Маршрутизация',mode),dest,hint,detail);
      update();
    }else{
      form.append(element('p','Общий VPN сервера · '+(state.connections.find(c=>c.id===state.primary)?.name||'Основное подключение')),
        element('p','Весь трафик идёт через основной VPN и его резерв. Действуют настройки доступа к LAN и Bonjour сервера.','as-muted'),
        networkInfo(()=>addDevice(name.value,'vpn')));
    }
    form.append(submit);
    form.onsubmit = e => {
      e.preventDefault();
      const peerName=name.value.trim();
      const data={name:peerName,mode:integrated?mode.value:'common'};
      if(data.mode!=='common'){
        if(mode.value==='vpn')data.client=client.value;
        else{
          if(!confirm('Применять общие правила роутера? Трафик без правила может выйти напрямую через WAN.'))return;
          data.confirm_unifi=true;
        }
      }
      perform('add', data, result => {
        if (inOpenDialog(form)) showPeer({id:result.id,name:peerName});
      });
    };
    body.append(form); name.focus();
  }
  async function loadPeerQr(id, target) {
    try {
      const {images:frames}=await request('export',{id,format:'qr'});
      if (!inOpenDialog(target)) return;
      if (!Array.isArray(frames) || !frames.length) throw Error();
      const img=element('img'), caption=element('p',undefined,'as-qr-caption');
      let index=0;
      function display() {
        const number=(index+1)+' из '+frames.length;
        img.alt='QR '+number;
        img.src=frames[index];
        caption.textContent='Кадр '+number;
      }
      display();
      target.replaceChildren(element('p','Отсканируйте в AmneziaVPN','as-muted'),img);
      if (frames.length>1) {
        target.append(caption);
        qrTimer=setInterval(()=>{
          if (!inOpenDialog(img)) { stopQr(); return; }
          index=(index+1)%frames.length;
          display();
        },qrFrameMs);
      }
    } catch {
      if (inOpenDialog(target)) target.replaceChildren(element('p','Не удалось загрузить QR-код. Чтобы повторить, откройте профиль ещё раз.','as-error'));
    }
  }
  function showPeer(peer) {
    const body=dialog(peer.name), qr=element('div',undefined,'as-export');
    qr.append(element('p','Загрузка QR-кода…','as-muted'));
    const downloads=element('div',undefined,'as-actions');
    const feedback=element('div');
    feedback.setAttribute('role','status');
    function exportButton(label, format, use) {
      const control=button(label,async()=>{
        if (control.disabled || busy) return;
        control.disabled=true;
        feedback.replaceChildren();
        try {
          const {text}=await request('export',{id:peer.id,format});
          if (inOpenDialog(body)) await use(text);
        } catch {
          if (inOpenDialog(body)) feedback.textContent='Не удалось получить профиль. Попробуйте ещё раз.';
        } finally { control.disabled=false; }
      });
      return control;
    }
    downloads.append(exportButton('Скопировать ссылку','vpn',async text=>{
      try {
        await navigator.clipboard.writeText(text);
        if (inOpenDialog(body)) feedback.textContent='Ссылка AmneziaVPN скопирована.';
      } catch {
        if (!inOpenDialog(body)) return;
        const value=element('textarea'); value.readOnly=true; value.value=text;
        feedback.replaceChildren(field('Скопируйте ссылку для AmneziaVPN',value));
        value.focus(); value.select();
      }
    }),exportButton('Скачать .conf','conf',text=>{
      const a=element('a'), url=URL.createObjectURL(new Blob([text],{type:'text/plain'}));
      a.href=url; a.download='awg-'+peer.id.slice(0,10)+'.conf';
      body.append(a); a.click(); a.remove();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }));
    body.append(qr, downloads, feedback, button('Отозвать доступ', () => {
      if (confirm('Отозвать профиль устройства «' + peer.name + '»?')) perform('revoke', {id:peer.id}, closeDialog);
    }, 'as-danger'));
    void loadPeerQr(peer.id,qr);
  }
  function peerStatus(peer) {
    let status='unknown';
    if (sampledAt!==null) {
      if (!state.enabled || !state.running) status='offline';
      else if ('online' in peer) status=peer.online===null?'unknown':peer.online?'online':'offline';
      else if (Number.isFinite(state.observed_at) && Number.isSafeInteger(peer.handshake) &&
               peer.handshake>=0 && peer.handshake<=state.observed_at && (peer.handshake>0 || peer.received!=null)) {
        status=peer.handshake>0 && state.observed_at-peer.handshake<=handshakeWindowSec ? 'online' : 'offline';
      }
    }
    const labels={online:'В сети',offline:'Не в сети',unknown:'Нет данных'};
    const badge=element('span',labels[status],'as-peer-state');
    badge.dataset.state=status;
    badge.title=status==='unknown' ? 'Нет свежих данных от сервера.' :
      'Устройство считается в сети, если за последние 3 минуты был успешный обмен ключами.';
    return badge;
  }
  function render() {
    if (!state) return;
    if (options.onToolbar) options.onToolbar(state.configured, configure, addDevice);
    else actions.replaceChildren(button(state.configured ? 'Настроить сервер' : 'Создать сервер', ()=>{selectTab(false);configure()}, 'as-primary'));
    status.replaceChildren(); cardFoot.replaceChildren(); peers.replaceChildren(); empty.replaceChildren();
    card.hidden=!state.configured;
    empty.hidden=state.configured;
    if (!state.configured) {
      empty.append(element('h3', 'Сервер ещё не настроен'),
        element('p', 'Выберите исходящее подключение, затем добавьте устройства.', 'as-muted'));
      return;
    }
    const exitName = id => state.connections.find(c => c.id === id)?.name || '—';
    const active = state.running && state.active_exit;
    const phase = sampledAt===null ? 'Нет данных' : !state.enabled ? 'Выключен' : !state.running ? 'Ожидание запуска' :
      !active ? 'Общий VPN недоступен' : state.primary === active ? 'Работает' : 'Через резерв';
    const tone=sampledAt===null || !state.enabled ? '' : !state.running ? 'pending' : !active ? 'error' : state.primary===active ? 'active' : 'fallback';
    const badge=element('span',undefined,'awg-status as-state');
    badge.append(element('i',undefined,'awg-dot dot '+tone),document.createTextNode(phase));
    const title=element('div',undefined,'awg-card-title card-title');
    const address=button(state.endpoint+':'+state.port,configure,'awg-name');
    address.title='Настроить сервер';
    title.append(address);
    function line(label,value) {
      const row=element('div',undefined,'awg-card-line line');
      row.append(element('span',label),value);
      return row;
    }
    const value=text=>element('span',text,'awg-card-value value');
    const total=value(traffic?.received==null?'—':bytes(traffic.received+traffic.sent));
    total.title='Сумма по текущим устройствам с момента запуска VPN-сервера. Принято: '+bytes(traffic?.received)+' · Отправлено: '+bytes(traffic?.sent);
    status.append(title,line('Состояние',badge),line('Общий выход VPN',value(sampledAt===null?'—':exitName(active))),
      line('Общий трафик устройств',total));
    cardFoot.append(element('span','Основное подключение: '+exitName(state.primary),'awg-muted'));
    if (state.enabled) cardFoot.append(button('Выключить сервер', () => {
      if (confirm('Отключить VPN для всех устройств этого сервера?')) perform('configure', {enabled:false}, () => {});
    },'awg-file'));
    if (!options.devicesHost) {
      const hdr=element('header',undefined,'as-heading');
      hdr.append(element('h3','Устройства'),button('Добавить устройство',addDevice,'as-primary'));
      peers.append(hdr);
    }
    if (!state.peers.length) { peers.append(element('p', 'Для каждого устройства создаётся свой профиль.', 'as-muted')); return; }
    const wrap = element('div', undefined, 'as-scroll'), table = element('table'), head = element('thead'), labels = element('tr');
    for (const label of ['Устройство','Состояние','Адрес','Последний обмен ключами','Принято','Отправлено']) labels.append(element('th',label));
    head.append(labels); table.append(head);
    const tbody = element('tbody');
    for (const p of state.peers) {
      const row = element('tr'), name = element('td'), presence=element('td');
      name.append(button(p.name, () => showPeer(p),'awg-file'));
      {
        const detail=element('div',undefined,'as-muted');
        const label=serverExitLabel(p,state.connections.find(c=>c.id===state.primary)?.name);
        detail.append(options.onPolicies&&p.native?.mac?button(label,()=>options.onPolicies(p.native.mac),'awg-file'):element('span',label));
        detail.title=p.native?.mac?'UniFi · '+p.native.address+' · '+p.native.mac:'Выбранный выход для устройств без индивидуальной политики';
        name.append(detail);
      }
      presence.append(peerStatus(p));
      const address=element('td',p.native?.address||p.ip);
      address.title='AWG · '+p.ip;
      row.append(name, presence, address, element('td', p.handshake ? new Date(p.handshake * 1000).toLocaleString() : p.received == null ? '—' : 'Ожидание подключения'),
        element('td', bytes(p.received)), element('td', bytes(p.sent)));
      tbody.append(row);
    }
    table.append(tbody); wrap.append(table); peers.append(wrap, element('p', 'Счётчики трафика с момента запуска VPN-сервера.', 'as-muted'));
  }
  const timer = setInterval(poll, pollMs); poll();
  return () => { alive=false; clearInterval(timer); closeDialog(); peers.remove(); shell.remove(); };
}
