/* UniFi omits devices without a switch/AP history from its device picker.
 * Use the same offline client cache as UniFi's manual add form. This component
 * never updates the controller, creates history, or marks a client online. */
const React=i(602086), hooks=i(977872), actions=i(715934), clients=i(656007),
      prefs=i(340240), status=i(626044).N7;
const localSettings=()=>/^\/network\/default\/settings\/(?:objects|policy-table)(?:\/|$)/.test(location.pathname);
function registered(rows){
  if(!Array.isArray(rows))return [];
  return rows.filter(r=>r&&/^02(:[0-9a-f]{2}){5}$/.test(r.mac)&&typeof r.name==='string'&&r.name.trim()&&r.name.length<=128);
}
function Labels(){
  const dispatch=hooks.wA(), list=hooks.d4(clients.GB), hours=hooks.d4(prefs.lW),
        allTime=hooks.d4(clients.xD).length>0,
        [known,setKnown]=React.useState([]), attempts=React.useRef(new Map());
  React.useEffect(()=>{
    if(!localSettings())return;
    const controller=new AbortController();
    attempts.current.clear();
    async function read(){
      try{
        const res=await fetch('/proxy/network/awg-native/panel/devices',{credentials:'same-origin',
          signal:controller.signal,cache:'no-store',redirect:'error'});
        const data=res.ok?registered(await res.json()):[];
        if(controller.signal.aborted||!localSettings()||!data.length)return;
        // Objects list initially loads active clients only. The manual-add
        // action extends an existing history collection, never creates one.
        if(!allTime)await dispatch(actions.QG({queryParams:{withinHours:hours}}));
        if(!controller.signal.aborted&&localSettings())setKnown(data);
      }catch(_){}
    }
    read();
    return ()=>controller.abort();
  },[hours,allTime,dispatch]);
  React.useEffect(()=>{
    if(!localSettings()||!Array.isArray(list)||!known.length)return;
    const present=new Set(list.map(r=>r.mac));
    for(const {mac,name,ip} of known){
      if(present.has(mac))continue;
      // The async native history request can replace the cache after mount.
      // Bound retries even on a firmware with a different reducer.
      const count=attempts.current.get(mac)||0;
      if(count>=3)continue;
      attempts.current.set(mac,count+1);
      const data={id:mac,mac,name,display_name:name,ip,awgRegistered:true};
      dispatch(allTime?actions.L5(mac,data,status.ALL_TIME_OFFLINE):actions.L5(mac,data,status.OFFLINE,{queryParams:{withinHours:hours}}));
      present.add(mac);
    }
  },[known,list,hours,allTime,dispatch]);
  React.useEffect(()=>()=>dispatch((send,getState)=>{
    // Only the local, temporary row we supplied. Never remove a controller row.
    for(const row of clients.GB(getState())){
      if(row.awgRegistered===true&&attempts.current.has(row.mac))send(actions.oO(row.mac,status.OFFLINE));
    }
  }),[dispatch]);
  return null;
}
e.exports=Page=>function AwgDevicePage(props){
  return React.createElement(React.Fragment,null,React.createElement(Page,props),React.createElement(Labels));
};
