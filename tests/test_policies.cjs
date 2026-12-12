const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const p={};vm.runInNewContext(fs.readFileSync(__dirname+'/../package/policies.js','utf8'),p);
const mac='02:00:11:22:33:44',peer={name:'Phone',native:{mac,mode:'unifi'}};
const obj={...p.peerRoute(peer,'DOMAIN','  Example.org, example.org','exit1',true),id:'object1',hits:42};
const vpns=['exit1','exit2'].map(_id=>({_id,purpose:'vpn-client',enabled:true}));
test('domain, IP, Kill Switch, malformed networks',()=>{
  assert.equal(obj.route.domains.values.join(','),'example.org');
  assert.equal(obj.route.kill_switch,true);
  assert.equal(obj.targets[0].value,mac);
  assert.equal(p.peerRoute(peer,'IP','1.1.1.1 8.8.8.0/24','exit2',false).route.ip_addresses.values.length,2);
  assert.throws(()=>p.peerRoute(peer,'IP','300.0.0.0/33','exit2',true));
  assert.throws(()=>p.peerRoute(peer,'DOMAIN','https://invalid','exit2',true));
  assert.throws(()=>p.gatewayRoutes('/login','',null));
});
test('single native object, preserve unrelated fields, undo after readback',async()=>{
  let item={...obj,secure:{enabled:true,custom:12}};
  const calls=[];
  const api=p.gatewayRoutes('/network/default/settings/vpn/amnezia-server','',async(url,params)=>{
    calls.push(url);
    if(params.method==='PUT'){
      assert.ok(url.endsWith('/object-oriented-network-config/object1'));
      assert.equal(params.headers['X-CSRF-Token'],'fixture');
      item=JSON.parse(params.body);
      assert.equal(item.secure.custom,12);assert.ok(!('hits' in item));
    }
    return {headers:{get:()=> 'fixture'},ok:true,status:200,json:async()=>url.endsWith('trafficroutes')?[]:[item]};
  });
  const plans=p.planRoutes(await api.list(),['obj-object1'],'vpn','exit2',vpns),undo=[];
  await p.applyRouteChanges(api,plans,change=>undo.push(change));
  assert.equal(item.route.network_id,'exit2');
  await p.applyRouteChanges(api,undo,()=>{});
  assert.equal(item.route.network_id,'exit1');
  item.name='edited in UniFi';
  await assert.rejects(p.applyRouteChanges(api,plans,()=>{}));
  assert.ok(calls.every(path=>path.startsWith('/proxy/network/v2/api/site/default/')));
});
test('refuse disabled vpn, duplicates, unknown format',()=>{
  const r=p.uniObject(obj);
  assert.throws(()=>p.planRoutes([r],[r._id],'vpn','disabled',vpns));
  assert.throws(()=>p.planRoutes([r,r],[r._id],'off','',vpns));
  assert.throws(()=>p.planRoutes([{...r,kill_switch_enabled:null}],[r._id],'off','',vpns));
});

test('show WAN and VPN names and never expose unresolved IDs',()=>{
  const id='12340001-abcd-0000-0000-abcdef123456';
  const known=[{_id:id,name:'Fiber',group:'WAN2',purpose:'wan'},{_id:'vpn',name:'London',purpose:'vpn-client'}];
  assert.equal(p.outputName(id,known),'Fiber · WAN2');
  assert.equal(p.outputName('vpn',known),'London');
  assert.equal(p.outputName(id,[]),'Выход недоступен');
  assert.equal(p.outputName(null,known),'По умолчанию');
});
test('UniFi pause and Route are independent switches',async()=>{
  let original={...obj,enabled:false};
  const item=p.uniObject(original);
  assert.equal(item.enabled,false);
  assert.equal(item.original.route.enabled,true);
  const resumed=p.planRoutes([item],[item._id],'on','',vpns)[0].after;
  assert.equal(resumed.original.enabled,true);
  assert.deepEqual(resumed.original.route,original.route);
  assert.equal(p.planRoutes([item],[item._id],'vpn','exit2',vpns)[0].after.enabled,false);
  assert.equal(p.planRoutes([resumed],[resumed._id],'off','',vpns)[0].after.original.route.enabled,true);
  assert.equal(p.canEditRoute(p.uniObject({...obj,enabled:true,route:{...obj.route,enabled:false}})),false);
  assert.throws(()=>p.planRoutes([p.uniObject({...obj,secure:{enabled:true}})],[item._id],'off','',vpns));
  assert.equal(p.ruleTargets(item)[0],'example.org');
  assert.equal(p.ruleSource(item,[peer],new Map())[0],'Phone · AWG');
  assert.equal(p.ruleSource(item,[],new Map([[mac,'Tablet']]))[0],'Tablet');
});

test('refresh protects drafts if an edited rule is changed, duplicated or removed',()=>{
  const a={_id:'a',enabled:true},b={_id:'b',enabled:true};
  const items=[a,b];
  assert.equal(p.changedRoutes(items,[{...a,enabled:false},b],['b']),false);
  assert.equal(p.changedRoutes(items,[b,{enabled:true,_id:'a'}],['a','b','a','']),false);
  for(const rows of [[b],[b,a,a],[{...a,enabled:false},b]]){
    assert.equal(p.changedRoutes(items,rows,['a']),true);
  }
  assert.equal(p.changedRoutes(items,[],[]),false);
});
test('focus + visible give one refresh; hiding and leaving cancel pending refresh',()=>{
  const window=new EventTarget(),document=new EventTarget(),timers=new Map();
  let i=0,reads=0;
  Object.assign(p,{window,document,setTimeout:fn=>{timers.set(++i,fn);return i},clearTimeout:t=>timers.delete(t)});
  const finish=()=>{for(const fn of timers.values())fn();timers.clear()};
  const end=p.whenPolicyVisible(()=>reads++);
  const focus=()=>window.dispatchEvent(new Event('focus'));
  const visible=hidden=>{document.hidden=hidden;document.dispatchEvent(new Event('visibilitychange'))};
  visible(true);focus();finish();assert.equal(reads,0);
  visible(false);focus();finish();assert.equal(reads,1);
  focus();visible(true);finish();assert.equal(reads,1);
  visible(false);end();focus();visible(false);finish();assert.equal(reads,1);
});
test('device labels use the selected VPN, rules, or legacy default without leaking identifiers',()=>{
  const ui={};vm.runInNewContext(fs.readFileSync(__dirname+'/../package/server-view.js','utf8'),ui);
  const label=native=>ui.serverExitLabel({native},'First');
  assert.equal(label(null),'Общий VPN · First');
  assert.equal(label({mac,mode:'unifi'}),'По правилам UniFi');
  assert.equal(label({mac,mode:'vpn',exit_name:'Second'}),'Second');
  assert.equal(label({mac,mode:'vpn',exit_status:'paused'}),'Правило на паузе');
  assert.equal(label({mac,mode:'vpn',exit_status:'missing'}),'Правило не найдено');
  assert.equal(label({mac,mode:'vpn',object_id:'rule'}),'VPN · нет данных');
});
