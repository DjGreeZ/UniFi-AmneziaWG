"use strict";
i.d(t,{A:()=>VpnFrame});
const React=i(602086), h=React.createElement, useTheme=i(418905).u, Tokens=i(11203).Ay;
const panelTopGap=8, headerAnchor=29;
const css=`
[data-awg-vpn-frame]{box-sizing:border-box;min-width:0;min-height:60px;display:flex;flex-direction:column;gap:inherit;flex:0 0 auto;margin:0 8px 8px 0;border:1px solid var(--awg-vpn-accent);border-radius:8px}
[data-awg-vpn-frame] [data-awg-panel]{border:0}
[data-awg-vpn-line]{position:absolute;inset:0;width:100%;height:100%;overflow:hidden;pointer-events:none;color:var(--awg-vpn-accent)}
`;

function drawConnector(selected,panel,svg) {
  const card=selected.getBoundingClientRect(), column=panel.parentElement.getBoundingClientRect();
  const bounds=svg.getBoundingClientRect(), group=svg.firstElementChild;
  const x1=card.right-bounds.left, x2=panel.getBoundingClientRect().left+0.5-bounds.left;
  const y1=card.top+card.height/2-bounds.top;
  // The receiving point belongs to the detail column. Its position must not
  // depend on the height of the page that is loading or being scrolled.
  const y2=column.top+panelTopGap+headerAnchor-bounds.top;
  if (!card.height || !column.width || x2<=x1 || y1<0 || y1>bounds.height ||
      y2<0 || y2>bounds.height || y2+bounds.top>column.bottom) {
    group.setAttribute('visibility','hidden');
    return;
  }
  const mid=(x1+x2)/2, direction=Math.sign(y2-y1);
  const r=Math.min(5,(x2-x1)/2,Math.abs(y2-y1)/2);
  const path=r ? `M${x1} ${y1} H${mid-r} Q${mid} ${y1} ${mid} ${y1+direction*r} V${y2-direction*r} Q${mid} ${y2} ${mid+r} ${y2} H${x2}`
               : `M${x1} ${y1} H${x2}`;
  group.firstElementChild.setAttribute('d',path);
  const dot=group.lastElementChild;
  dot.setAttribute('cx',x2);
  dot.setAttribute('cy',y2);
  group.setAttribute('visibility','visible');
}

function VpnFrame({layout:Layout,active,children,...layoutProps}) {
  const card=React.useRef(null), frame=React.useRef(null), overlay=React.useRef(null);
  const {themeName}=useTheme();
  const [sidebar,detail]=children;
  React.useLayoutEffect(()=>{
    const selected=card.current, panel=frame.current, svg=overlay.current;
    if (!selected || !panel || !svg) return;
    const draw=()=>drawConnector(selected,panel,svg);
    draw();
    const resize=new ResizeObserver(draw);
    resize.observe(panel.parentElement);
    resize.observe(svg);
    for (const item of selected.parentElement.children) resize.observe(item);
    window.addEventListener('scroll',draw,{capture:true,passive:true});
    window.addEventListener('resize',draw);
    return ()=>{
      resize.disconnect(); window.removeEventListener('scroll',draw,true);
      window.removeEventListener('resize',draw);
    };
  },[active]);
  const cards=React.Children.map(sidebar.props.children,item=>{
    if (!React.isValidElement(item) || !item.props.to) return item;
    const selected=item.props.to===active;
    return h('div',{ref:selected?card:null,'data-awg-vpn-card':selected?'active':'idle'},item);
  });
  return h(Layout,{...layoutProps,style:{...layoutProps.style,position:'relative',
    '--awg-vpn-accent':Tokens['desktop-color-ublue-06-'+themeName]||'#438bfa'}},
    React.cloneElement(sidebar,{},cards),
    React.cloneElement(detail,{paddingTop:panelTopGap+'px'},h('div',{ref:frame,'data-awg-vpn-frame':''},detail.props.children)),
    h('style',null,css),
    h('svg',{ref:overlay,'data-awg-vpn-line':'','aria-hidden':true,focusable:'false'},
      h('g',{visibility:'hidden'},
        h('path',{fill:'none',stroke:'currentColor',strokeWidth:1.25,strokeLinecap:'round'}),
        h('circle',{r:3,fill:'currentColor'}))));
}
