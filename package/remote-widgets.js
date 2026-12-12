'use strict';
// The installer bundles these widgets into both standalone entry points.
function remoteRate(n) {
  if (n==null) return '—';
  if (n>=1e9) return (n/1e9).toFixed(2)+' Gbps';
  if (n>=1e6) return (n/1e6).toFixed(2)+' Mbps';
  if (n>=1e3) return (n/1e3).toFixed(0)+' Kbps';
  return Math.round(n)+' bps';
}
function remoteThroughput(key, samples, now, metric) {
  const svg=(tag,attrs)=>{
    const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,String(v));
    return node;
  };
  const last=samples[samples.length-1];
  if (last && last.t>now) samples.length=0;
  if (!last || last.t!==now) {
    if (last && now-last.t>=15) samples.push({t:now-.01,rx:null,tx:null});
    samples.push({t:now,rx:metric?.received_bps??null,tx:metric?.sent_bps??null});
  }
  while (samples.length && samples[0].t<now-60) samples.shift();
  const canvas=svg('svg',{viewBox:'0 0 500 48',preserveAspectRatio:'none',role:'img',
    'aria-label':'Скорость приёма и передачи за последнюю минуту',class:'chart'});
  const ceiling=Math.max(1000,...samples.flatMap(v=>[v.rx||0,v.tx||0]))*1.25;
  const defs=svg('defs',{}); canvas.append(defs);
  for (const [field,color] of [['rx','#40bfe6'],['tx','#b77be1']]) {
    const id='gradient-'+key+'-'+field, gradient=svg('linearGradient',{id,x1:0,y1:0,x2:0,y2:1});
    gradient.append(svg('stop',{offset:0,'stop-color':color,'stop-opacity':'.5'}),
      svg('stop',{offset:1,'stop-color':color,'stop-opacity':'.05'}));
    defs.append(gradient);
    let points=[];
    function finish() {
      if (!points.length) return;
      const d=points.map(([x,y],j)=>(j?'L':'M')+x+','+y).join(' ');
      canvas.append(svg('path',{d:d+' L'+points[points.length-1][0]+',48 L'+points[0][0]+',48 Z',fill:'url(#'+id+')'}),
        svg('path',{d,fill:'none',stroke:color,'stroke-width':1}));
      points=[];
    }
    for (const sample of samples) {
      if (sample[field]==null) finish();
      else points.push([(sample.t-now+60)/60*500,48-sample[field]/ceiling*46]);
    }
    finish();
  }
  return canvas;
}
