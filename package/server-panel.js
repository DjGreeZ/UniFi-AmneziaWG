"use strict";
i.d(t,{A:()=>ServerPanel});
const React=i(602086), h=React.createElement, NativeLayout=i(794612).A;
const {A:Settings,nativeRequest}=i(790002), useTheme=i(418905).u;
const {Toolbar,Footer,Tabs,Events,PolicyEditor,panelTheme,styles:panelStyles}=i(790001);
const {Throughput,cardStyles}=i(790003);
const NativeButton=i(997872).A;
const Redux=i(977872),NetworkSelectors=i(197571),Networks=i(553732),Traffic=i(623568);
const styles=@@SERVER_CSS@@;
/* AWG_SERVER_VIEW */
function ServerPanel() {
  const host=React.useRef(null), devices=React.useRef(null), configure=React.useRef(null), addDevice=React.useRef(null);
  const summary=React.useRef(null), foot=React.useRef(null);
  const [settings,showSettings]=React.useState(false), [configured,setConfigured]=React.useState(null);
  const [traffic,setTraffic]=React.useState(null);
  const [tab,setTab]=React.useState('server'), [events,setEvents]=React.useState([]);
  const [formRequest,requestForm]=React.useReducer(n=>n+1,0);
  const {themeName}=useTheme();
  const [peers,setPeers]=React.useState([]),[focus,setFocus]=React.useState(''),[busy,lock]=React.useState('');
  const dispatch=Redux.wA(),native=Redux.d4(NetworkSelectors.Zl);
  React.useEffect(()=>{if(tab==='policies')Promise.resolve(dispatch(Networks.Sk(undefined,{resolveWithExisting:false}))).catch(()=>{})},[tab]);
  React.useEffect(()=>mountAmneziaServer(host.current,(action,data)=>nativeRequest('server/'+action,data),{
    onDevices:setPeers,onPolicies:mac=>{setFocus(mac);setTab('policies')},
    devicesHost:devices.current,statusHost:summary.current,footHost:foot.current,onTraffic:setTraffic,onEvents:setEvents,
    onToolbar(ready,open,add){configure.current=open;addDevice.current=add;setConfigured(ready)}
  }),[]);
  React.useLayoutEffect(()=>{if(formRequest) configure.current?.()},[formRequest]);
  return h(NativeLayout,{selectedSection:'amnezia-server'},h('div',{'data-awg-panel':'',style:panelTheme(themeName)},
    h('style',null,panelStyles+'\n'+cardStyles+'\n'+styles),
    h(Toolbar,{title:'AmneziaWG Server',description:'Удалённые устройства и их VPN-профили',
      actionLabel:configured?'Настроить сервер':'Создать сервер',busy:!!busy,actionDisabled:configured===null,
      onAction:()=>{showSettings(false);setTab('server');requestForm()},settingsOpen:settings,
      settingsLabel:'Настройки внешнего доступа',onSettings:()=>showSettings(open=>!open)}),
    !settings&&h(Tabs,{overview:'server',label:'Сервер',active:tab,onSelect:value=>{if(!busy){setFocus('');setTab(value)}}}),
    h('div',{hidden:settings||tab!=='server'},
      h('div',{ref:host}),
      h('section',{className:'awg-card',hidden:!configured,'aria-label':'Трафик сервера'},
        h('div',{ref:summary,className:'as-status'}),
        configured&&h(Throughput,{value:traffic,theme:themeName}),
        h('div',{ref:foot,className:'awg-card-foot'})),
      configured&&h('div',{className:'as-heading as-devices-heading'},h('h3',null,'Устройства'),
        h(NativeButton,{type:'button',variant:'primary',onClick:()=>addDevice.current?.()},'Добавить устройство')),
      h('div',{ref:devices,className:'as-shell as-device-list'})),
    !settings&&tab==='policies'&&h(PolicyEditor,{native,peers,focus,lock,onRefresh:()=>dispatch(Traffic.EO(undefined,{resolveWithExisting:false}))}),
    !settings&&tab==='events'&&h(Events,{events}),
    settings&&h('section',null,h('div',{className:'awg-tabs'},
      h('button',{type:'button',onClick:()=>showSettings(false)},'‹ К серверу'),h('span',null,'Настройки')),h(Settings)),
    h(Footer,{settings,busy:!!busy})));
}
