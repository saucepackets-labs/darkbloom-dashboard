// The Control Room's 3D scene (2026-12-23): hand-written WebGL2, no libraries, with a 2D still when
// WebGL isn't there. Made by Fable as docs/2026-12-23-ui-review/concept-v4.html; the shaders,
// meshes and camera are its code, while everything that means something comes from set() and jobs().
// It draws into `stage`, and reads `root` for the panels' places and this hour's bars.
//   const s = createScene(root, stage, macs.length)
//   s.set(view, words)   Macs, rings and alerts (lib/room.js); s.look(cam, sel, focus)  the camera
//   s.jobs(list)         one spark per paid job; s.refit() after the panels moved; s.destroy()
/* eslint-disable */
const MARKUP=`
<canvas id="rm-scene" role="img" aria-label="The Studio in the middle of the floor, with its model bay and Sandbox slots as light panels above it. Around it stand the other Macs that have the same model (inner ring) and the Sandbox Macs (outer ring); a lit lamp means busy now. Everything shown is also in the panels as text."></canvas>
<div class="rm-tag l" data-t="hub"></div><div class="rm-tag r nl" data-t="ra"></div><div class="rm-tag l nl" data-t="rb"></div><div id="rm-mtags"></div>
<div class="rm-tag c chip" data-t="b0"></div><div class="rm-tag c chip" data-t="b1"></div><div class="rm-tag c chip" data-t="b2"></div><div class="rm-tag c chip" data-t="b3"></div>
<svg id="rm-lead" aria-hidden="true"><path id="rm-lead-p" fill="none" stroke="rgba(255,255,255,.28)" stroke-width="1"/></svg>
<svg id="rm-ret" viewBox="0 0 220 220" aria-hidden="true"><circle cx="110" cy="110" r="46" stroke-width="1.5"/><circle cx="110" cy="110" r="78" stroke-width="1" opacity=".5"/>
  <g class="spin"><circle cx="110" cy="110" r="62" stroke-width="1" stroke-dasharray="3 7"/><path d="M110 2v18M110 200v18M2 110h18M200 110h18" stroke-width="1.5"/></g>
  <path d="M110 96v-10M110 124v10M96 110h-10M124 110h10" stroke-width="1.5"/></svg>
<div id="rm-call"><b></b><em></em><span></span></div>`;

export function createScene(root,stage,count){
stage.innerHTML=MARKUP;
const $=(q)=>root.querySelector(q), cv=$('#rm-scene'), ret=$('#rm-ret'), call=$('#rm-call');
const TAG={}; stage.querySelectorAll('.rm-tag').forEach(t=>TAG[t.dataset.t]=t);
const NM=Math.max(1,Math.min(6,count||1)), MULTI=NM>1, HS=[1,1.12,1.62,1.3,1.62,1.62][NM-1];   // Darkbloom's ring widens to sit over every Mac
// x, size and depth of each Mac on the floor (from four they stand in two rows, this Mac in front); the rest comes with set()
const MACS=[[[0,1]],[[-.84,.7],[.84,.7]],[[-1.24,.52],[0,.52],[1.24,.52]],[[-.72,.5,.8],[.72,.5,.8],[-.72,.5,-.85],[.72,.5,-.85]],[[0,.46,.85],[-1.28,.46,.85],[1.28,.46,.85],[-.68,.46,-.85],[.68,.46,-.85]],
  [[0,.46,.85],[-1.28,.46,.85],[1.28,.46,.85],[0,.46,-.85],[-1.28,.46,-.85],[1.28,.46,-.85]]][NM-1].map(l=>({x:l[0],z:l[2]||0,s:l[1],name:'',slotNames:[],bays:[],st:{link:true,model:'paused',slot:-1,dim:true}}));
let ALERTS=[], sel=null, focus=0, lastInput=performance.now();
const mq=matchMedia('(prefers-reduced-motion: reduce)'), still=()=>mq.matches, isPhone=()=>innerWidth<=1060;
const ms=(i)=>MACS[i].st, hot=(i)=>{const t=ms(i); return !t.dim&&(!t.link||t.model==='none');};
function setSlots(m,names){ m.slotNames=names.slice(0,3); const n=m.slotNames.length, pitch=1.74/Math.max(n,1);
  m.bays=[[0,.42,.80,.33]].concat(m.slotNames.map((_,k)=>[(k-(n-1)/2)*pitch,-.47,pitch/2-.055,.31])); while(m.bays.length<4) m.bays.push([0,0,0,0]); }
MACS.forEach(m=>setSlots(m,[]));
// slot labels shorten themselves when the slots are too close together on screen for the full names
let slotShort=false; function slotText(){ const F=MACS[focus]; for(let k=0;k<3;k++) TAG['b'+(k+1)].textContent=(slotShort?(F.slotNames[k]||'').replace('macOS','Mac'):F.slotNames[k])||''; }

// ================= small matrix kit =================
const V3={sub:(a,b)=>[a[0]-b[0],a[1]-b[1],a[2]-b[2]], cross:(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]], dot:(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2],
  norm:(a)=>{const l=Math.hypot(a[0],a[1],a[2])||1; return [a[0]/l,a[1]/l,a[2]/l];}};
function persp(fy,asp,n,f){const t=1/Math.tan(fy/2); return [t/asp,0,0,0, 0,t,0,0, 0,0,(f+n)/(n-f),-1, 0,0,2*f*n/(n-f),0];}
function look(e,c){const z=V3.norm(V3.sub(e,c)), x=V3.norm(V3.cross([0,1,0],z)), y=V3.cross(z,x); return [x[0],y[0],z[0],0, x[1],y[1],z[1],0, x[2],y[2],z[2],0, -V3.dot(x,e),-V3.dot(y,e),-V3.dot(z,e),1];}
function mul(a,b){const o=new Array(16); for(let c=0;c<4;c++) for(let r=0;r<4;r++) o[c*4+r]=a[r]*b[c*4]+a[4+r]*b[c*4+1]+a[8+r]*b[c*4+2]+a[12+r]*b[c*4+3]; return o;}

// ================= scene model =================
const HERO={hx:1,hz:1,h:.96}, MINI=.07, RA_R=3.1, RB_R=4.4;
let HUB_Y=3.8;
const COL={inf:[.60,.54,1.0], sb:[.22,.86,.62], hot:[1.0,.30,.15], ink:[1,1,1]};
const macTop=(m)=>(HERO.h+.2)*m.s, brkY=(m)=>(HUB_Y+HERO.h*m.s)/2+.15;
function lit(n,k,seed){const a=[...Array(n).keys()]; let s=seed; for(let i=n-1;i>0;i--){s=(s*16807)%2147483647; const j=s%(i+1); [a[i],a[j]]=[a[j],a[i]];} const o=new Uint8Array(n); a.slice(0,k).forEach(i=>o[i]=1); return o;}
// each ring holds the other Macs; the Studio's own place is an empty pad (index `me`), and it counts as busy when it is.
// Popular models have 400+ Macs: those stand in up to three rows, and shrink if that still isn't room enough.
function ringSpec(net,mineBusy,r,seed,at,col){ if(!net) return {n:0,r,col,pts:[],s:MINI};
  const n=net.n, own=net.mine??NM, rows=Math.min(3,Math.ceil(n/140)), per=Math.ceil(n/rows), others=Math.max(0,n-own), on=lit(others,Math.max(0,Math.min(others,(net.busy||0)-mineBusy)),seed), pts=[], me=Math.floor(at*per); let k=0;
  for(let i=0;i<n;i++){ const row=Math.floor(i/per), m=Math.min(per,n-row*per), a=((i%per)+(row%2)*.5)/m*6.2832+.13, rr=r-row*.2, p=[Math.cos(a)*rr,0,Math.sin(a)*rr];
    if(i>=me&&i<me+own){pts.push({p,me:true,a}); continue;} if(k<others) pts.push({p,a,on:!!on[k++]}); }
  return {n:pts.length,r,col,pts,s:Math.min(MINI,r*6.2832/per*.38)};}
let RA=ringSpec(null,0,RA_R,7,.21,COL.inf), RB=ringSpec(null,0,RB_R,13,.8,COL.sb);
const sparks=[], jobQ=[], pulseM=new Float32Array(NM); let jobWait=0, netA=.4, netB=5, time=0;
const bez=(a,b,c,t)=>{const u=1-t; return [u*u*a[0]+2*u*t*b[0]+t*t*c[0], u*u*a[1]+2*u*t*b[1]+t*t*c[1], u*u*a[2]+2*u*t*b[2]+t*t*c[2]];};
function spark(to,col,mine,job){const l=Math.hypot(to[0],to[2])||1, a=mine>=0?[to[0],HUB_Y-.05,to[2]]:[to[0]/l*.86*HS,HUB_Y,to[2]/l*.86*HS];
  const b=mine>=0?[to[0],(HUB_Y+to[1])/2,to[2]]:[to[0]*.97,HUB_Y*.94,to[2]*.97]; sparks.push({a,b,c:to,t:0,v:mine>=0?.6:.62,col,mine,job});}
// colour and strength of each light panel on a Mac, its status light and the light it throws on the floor
function bayLook(i){ const t=ms(i), b=.5+.5*Math.sin(time*2.4), all=!t.link; if(t.dim) return [0,1,2,3].map(k=>({c:COL.ink,i:0,e:k>MACS[i].slotNames.length?0:.22}));
  const o=[ all||t.model==='none'?{c:COL.hot,i:0,e:.9}: t.model==='paused'?{c:COL.ink,i:.01,e:.35}: t.act==='idle'?{c:COL.inf,i:.05,e:.55}:{c:COL.inf,i:.30+.5*pulseM[i],e:1} ];
  for(let k=0;k<3;k++) o.push(k>=MACS[i].slotNames.length?{c:COL.ink,i:0,e:0}: all?{c:COL.hot,i:0,e:.55}: t.slot===k?{c:COL.sb,i:.55+.25*b,e:1,lift:.07}:t.closed?{c:COL.ink,i:0,e:.22}:{c:COL.ink,i:.01,e:.26});
  return o; }
function macLight(i){ const t=ms(i), h=hot(i); if(t.dim) return {led:[.2,.2,.2],glow:[.07,.07,.08],beam:[.3,.3,.32]};
  return {led:h?COL.hot.map(x=>x*(.35+.65*(Math.sin(time*5)>0?1:0))):t.slot>=0?COL.sb:COL.ink,
          glow:(h?COL.hot:t.slot>=0?COL.sb:COL.inf).map(x=>x*(h?.55:t.slot>=0?.8:t.act==='model'||(t.model==='on'&&!t.act)?.55+.5*pulseM[i]:.2)), beam:h?COL.hot:t.slot>=0?COL.sb:t.act==='model'?COL.inf:COL.ink}; }

// ================= camera =================
const cam={yaw:.46,pitch:.36,dist:20,t:[0,1.2,0],oy:0,ox:0}, from={...cam,t:[0,1.2,0]}; let goal={...cam}, camName='over', camT=1, fitD=20, sway=0, OYC=0;
let VP=null, EYE=[0,0,1], RIGHT=[1,0,0], UP=[0,1,0], W=1, H=1, DPR=1, OX=0, OY=0, FW=600, FH=500, FX0=0, FX1=600, FY0=0, FY1=500;
const FOV=30*Math.PI/180;
function goals(n){const ph=isPhone(), F=MACS[focus], s=F.s, cw=(call.offsetWidth||300), shift=(ppu)=>(sel!=null&&!ph)?Math.max(0,Math.min((104+cw-60)/2,(FW-2.7*s*ppu)/2-8))*2/W:0,
  OXL=OX-shift(Math.min(FH/(HUB_Y+1.15),FW/3.4)), OXC=OX-shift(Math.min(FH/(3.0*s),FW/(3.9*s))), dFor=(wu,hu)=>(H/2)/Math.min(FH/hu,FW/wu)/Math.tan(FOV/2), dl=dFor(3.4,HUB_Y+1.15), dc=dFor(3.9*s,3.0*s);
  return {over:{yaw:.46,pitch:ph?.42:.34,dist:fitD,t:[0,HUB_Y*.33,0],oy:OY,ox:OX}, link:{yaw:.72,pitch:.07,dist:dl,t:[F.x*.6,(HUB_Y+.35)/2,F.z],oy:OYC,ox:OXL},
    core:{yaw:.34,pitch:.5,dist:dc,t:[F.x,.7*s,F.z+.15*s],oy:OYC,ox:OXC}, slots:{yaw:-.42,pitch:.56,dist:dc,t:[F.x,.7*s,F.z-.05*s],oy:OYC,ox:OXC}}[n];}
function setCam(n){const same=n==='over'&&camName==='over'&&camT>=1; camName=n; Object.assign(from,{yaw:cam.yaw,pitch:cam.pitch,dist:cam.dist,oy:cam.oy,ox:cam.ox,t:cam.t.slice()}); goal=goals(n); camT=(still()||same)?1:0; if(camT>=1) camApply(1);}
function camApply(e){cam.yaw=from.yaw+(goal.yaw-from.yaw)*e; cam.pitch=from.pitch+(goal.pitch-from.pitch)*e; cam.dist=from.dist+(goal.dist-from.dist)*e; cam.oy=from.oy+(goal.oy-from.oy)*e; cam.ox=from.ox+(goal.ox-from.ox)*e; for(let i=0;i<3;i++) cam.t[i]=from.t[i]+(goal.t[i]-from.t[i])*e;}
function matrices(c,ox,oy){const y=c.yaw+sway, cp=Math.cos(c.pitch), eye=[c.t[0]+c.dist*Math.sin(y)*cp, c.t[1]+c.dist*Math.sin(c.pitch), c.t[2]+c.dist*Math.cos(y)*cp];
  const P=persp(FOV,W/H,.3,140), Vm=look(eye,c.t), pi=[1/P[0],1/P[5],ox,oy]; for(let k=0;k<4;k++){P[k*4]+=ox*P[k*4+3]; P[k*4+1]+=oy*P[k*4+3];}
  return {vp:mul(P,Vm),eye,right:[Vm[0],Vm[4],Vm[8]],up:[Vm[1],Vm[5],Vm[9]],fwd:[-Vm[2],-Vm[6],-Vm[10]],pi};}
function projWith(vp,p){const x=vp[0]*p[0]+vp[4]*p[1]+vp[8]*p[2]+vp[12], y=vp[1]*p[0]+vp[5]*p[1]+vp[9]*p[2]+vp[13], w=vp[3]*p[0]+vp[7]*p[1]+vp[11]*p[2]+vp[15];
  return [(x/w*.5+.5)*W,(1-(y/w*.5+.5))*H,w];}
const proj=(p)=>projWith(VP,p);
// the free part of the window, between the panels; the scene is fitted and centred inside it
function freeRect(){const s=stage.getBoundingClientRect(), all={x0:8,x1:W-8,y0:26,y1:H-10}; if(isPhone()) return all;
  const r=(q)=>{const e=$(q); if(!e) return null; const b=e.getBoundingClientRect(); return b.width?b:null;};
  const top=r('.rm-alertbar'), st=r('.rm-strip'), l=r('.rm-left'), rt=r('.rm-right'); if(!st||!l||!rt) return all;
  return {x0:l.right-s.left+10,x1:rt.left-s.left-10,y0:(top?top.bottom-s.top:0)+30,y1:st.top-s.top-16};}
function refit(){
  const s=stage.getBoundingClientRect(); W=Math.max(1,s.width); H=Math.max(1,s.height);
  HUB_Y=Math.max(2.9,Math.min(3.8,2.2+2.2*(H/W)*1.2));
  const f=freeRect(), fw=Math.max(40,f.x1-f.x0), fh=Math.max(40,f.y1-f.y0); FW=fw; FH=fh; FX0=f.x0; FX1=f.x1; FY0=f.y0-30; FY1=f.y1+10;
  const pts=[[0,HUB_Y+.45,0]]; for(let i=0;i<24;i++){const a=i/24*6.2832; pts.push([Math.cos(a)*(RB_R+.2),0,Math.sin(a)*(RB_R+.2)]);}
  const g0=goals('over'); let lo=7, hi=90, by=H/2;
  for(let it=0;it<22;it++){const d=(lo+hi)/2, m=matrices({...g0,dist:d,yaw:g0.yaw-sway},0,0); let x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;
    for(const p of pts){const q=projWith(m.vp,p); x0=Math.min(x0,q[0]); x1=Math.max(x1,q[0]); y0=Math.min(y0,q[1]); y1=Math.max(y1,q[1]);}
    if(x1-x0<=fw&&y1-y0<=fh){hi=d; by=(y0+y1)/2;} else lo=d;}
  fitD=hi; OX=((f.x0+f.x1)/2-W/2)/W*2; OY=-(((f.y0+f.y1)/2)-by)/H*2; OYC=-(((f.y0+f.y1)/2)-H/2)/H*2;
  goal=goals(camName); if(camT>=1) camApply(1);
}

// ================= WebGL2 renderer (hand-written; no libraries) =================
let gl=null, R=null;
const GLSL_COMMON=`#version 300 es
precision highp float;
uniform vec3 uHaze;
float hash(float n){return fract(sin(n)*43758.5453);}
float sdBox(vec2 p, vec2 b, float r){vec2 d=abs(p)-b+r; return length(max(d,0.))+min(max(d.x,d.y),0.)-r;}
vec3 tone(vec3 c){c=c/(1.+c*.55); return pow(max(c,0.),vec3(1./2.2));}
// the far haze: a little lighter along the horizon, so the hall's pillars read as silhouettes
vec3 fogC(vec3 d){ return vec3(.0035,.0042,.0062)+uHaze*(exp(-abs(d.y)*10.)+exp(-max(d.y,0.)*2.4)*.10); }
`;
const VS_METAL=`#version 300 es
layout(location=0) in vec3 aPos; layout(location=1) in vec3 aNrm; layout(location=2) in vec4 iPosS; layout(location=3) in vec4 iRotG;
uniform mat4 uVP; uniform float uMirror, uMaskK; uniform vec4 uOff, uFree; uniform vec2 uFe;
out vec3 vW; out vec3 vN; out vec3 vO; out vec3 vON; out vec3 vLamp;
void main(){ float c=cos(iRotG.x), s=sin(iRotG.x), vis=1.;
  if(uMaskK>0.){ vec4 cc=uVP*vec4(iPosS.xyz,1.); vec2 n=cc.xy/max(cc.w,.001);
    vis=mix(1.,smoothstep(uFree.x,uFree.x+uFe.x,n.x)*smoothstep(uFree.z,uFree.z-uFe.x,n.x)*smoothstep(uFree.y,uFree.y+uFe.y,n.y)*smoothstep(uFree.w,uFree.w-uFe.y,n.y),uMaskK); }
  vec3 p=aPos*iPosS.w*uOff.w*vis; vec3 q=vec3(c*p.x+s*p.z,p.y,-s*p.x+c*p.z)+iPosS.xyz+uOff.xyz; vec3 n=vec3(c*aNrm.x+s*aNrm.z,aNrm.y,-s*aNrm.x+c*aNrm.z);
  vW=q; vN=n; vO=aPos; vON=aNrm; vLamp=iRotG.yzw; q.y*=uMirror; gl_Position=uVP*vec4(q,1.); }`;
const FS_METAL=GLSL_COMMON+`
in vec3 vW; in vec3 vN; in vec3 vO; in vec3 vON; in vec3 vLamp;
uniform vec3 uCam, uLed, uGlow; uniform float uKind, uMirror, uKey, uFleet, uFogK, uH, uEmis, uReflPass; uniform vec4 uBayR[4]; uniform vec3 uBayC[4];
out vec4 o;
uniform sampler2D uEnv; uniform vec3 uHall;
// reflections come from a small generated picture of a studio (soft boxes, the hall, the glossy floor), blurred by roughness
vec3 env(vec3 r, float lod){ vec2 uv=vec2(atan(r.x,r.z)*.159155+.5, acos(clamp(r.y,-1.,1.))*.318310); vec3 t=textureLod(uEnv,uv,lod).rgb;
  return t*t*8.*mix(.40,1.,uKey)+uGlow*.10*smoothstep(.2,-.6,r.y); }
void main(){
  vec3 N=normalize(vN); vec3 eye=vec3(uCam.x,uCam.y*uMirror,uCam.z); vec3 Vv=normalize(eye-vW); float dist=length(eye-vW);
  float side=1.-abs(N.y); vec3 em=vec3(0.); vec3 c; float nv=max(dot(N,Vv),0.);
  if(uKind==3.){ vec3 toC=normalize(vec3(-vW.x,0.,-vW.z)+1e-4); float fc=max(dot(N,toC),0.);                // the hall: lit only by what spills from the middle
      c=vec3(.0010,.0011,.0014)+uHall*(fc*(.75*exp(-vW.y*.22)+.10)+max(N.y,0.)*.35)+vec3(.006,.008,.012)*pow(1.-nv,3.)*side; }
  else {
    if(uKind==1.){ float st=hash(floor(vO.y*240.))-.5; float st2=hash(floor(vO.y*61.))-.5; N=normalize(N+vec3(0.,(st*.032+st2*.02)*side,0.)); nv=max(dot(N,Vv),0.); }
    vec3 Rr=reflect(-Vv,N);
    vec3 alb=uKind==2.?vec3(.20,.21,.24):vec3(.80,.81,.83);
    float F=.50+.50*pow(1.-nv,4.);
    vec3 L=normalize(vec3(.22,1.,.38)); float lam=max(dot(N,L),0.);
    float lod=uKind==1.?3.0:uKind==2.?2.0:3.4;
    c=alb*(env(Rr,lod)*F+(.03+.15*lam*uKey)*vec3(.92,.95,1.));
    // brushed metal stretches highlights into vertical bands: a warm key from front right, a cool rim from back left
    vec2 nh=normalize(N.xz+1e-4), vh=normalize(Vv.xz+1e-4); float sideK=side*side;
    vec2 hk=normalize(normalize(vec2(.80,.60))+vh), hr=normalize(normalize(vec2(-.92,-.38))+vh);
    c+=alb*vec3(1.,.96,.90)*(pow(max(dot(nh,hk),0.),26.)*.30+pow(max(dot(nh,normalize(vec2(.80,.60))),0.),2.)*.10)*sideK*uKey;
    c+=alb*vec3(.55,.68,1.)*pow(max(dot(nh,hr),0.),14.)*.20*sideK*uKey;
    c+=alb*vec3(1.,.97,.92)*.09*pow(max(dot(Rr,L),0.),3.)*uKey;                                       // broad sheen from the softbox
    float hy=vO.y/uH;
    if(uKind==1.){
      c*=mix(.30,1.,smoothstep(0.,.50,hy))*mix(.25,1.,smoothstep(.026,.058,vO.y));                    // darker toward the floor, intake slot above the foot
      c+=alb*vec3(.95,.97,1.)*smoothstep(.30,.62,vON.y)*smoothstep(.97,.70,vON.y)*.16*uKey;           // fine bright line on the top edge
      if(vON.z>.9){ vec2 p=vO.xy;
        float u1=sdBox(p-vec2(-.68,.30),vec2(.046,.018),.018), u2=sdBox(p-vec2(-.53,.30),vec2(.046,.018),.018), sd=sdBox(p-vec2(-.24,.30),vec2(.120,.009),.006);
        float port=min(min(u1,u2),sd), px=fwidth(port)+.0015;
        c=mix(c,vec3(.003),smoothstep(px,-px*.5,port)); c+=vec3(.17)*smoothstep(.006,.0,abs(port-.005))*uKey*.45;
        float tg=min(sdBox(p-vec2(-.68,.30),vec2(.027,.0045),.003),sdBox(p-vec2(-.53,.30),vec2(.027,.0045),.003)); c+=vec3(.045)*smoothstep(px*.6,-px*.3,tg)*uKey;
        float led=length(p-vec2(.80,.30)); em+=uLed*(smoothstep(.016,.009,led)*3.+exp(-led*34.)*.38); }
      if(vON.y>.5){ c*=1.+(hash(floor(vO.x*150.))-.5)*.07+(hash(floor(vO.x*37.))-.5)*.04; c*=mix(.86,1.08,smoothstep(-1.,1.,vO.z));
        for(int i=0;i<4;i++){ float d=sdBox(vO.xz-uBayR[i].xy,uBayR[i].zw,.05); c+=uBayC[i]*alb*(exp(-max(d,0.)*6.)*.30+smoothstep(.03,-.05,d)*.12); } }
    } else if(uKind==0.){
      c*=mix(.34,1.,smoothstep(0.,.55,hy))*mix(.20,1.,smoothstep(.03,.085,vO.y))*uFleet;                 // small Macs: foot gap, lit lid, ports and a light in front, vent behind
      if(vON.y>.5){ float d=sdBox(vO.xz,vec2(.50),.22); c*=mix(.55,1.,smoothstep(.0,.05,abs(d-.035))); em+=vLamp*(smoothstep(.05,-.05,d)*1.15+exp(-max(d,0.)*5.)*.2)*uFleet; }
      else { em+=vLamp*.05*uFleet;
        if(vON.z>.9){ float pt=min(sdBox(vO.xy-vec2(-.52,.32),vec2(.17,.04),.035),sdBox(vO.xy-vec2(-.08,.32),vec2(.13,.04),.035)); c=mix(c,vec3(.004),smoothstep(.025,-.025,pt));
          float led=length(vO.xy-vec2(.70,.32)); em+=(vLamp*1.6+vec3(.22))*smoothstep(.085,.035,led)*uFleet; }
        else if(vON.z<-.9){ float gr=smoothstep(.70,.62,abs(vO.x))*smoothstep(.40,.46,vO.y)*smoothstep(.86,.80,vO.y); c*=mix(1.,.28+.22*sin(vO.x*52.)*sin(vO.y*52.),gr);
          float pr=sdBox(vO.xy-vec2(0.,.24),vec2(.52,.045),.035); c=mix(c,vec3(.006),smoothstep(.025,-.025,pr)*.85); } }
    } else {                                                                                          // Darkbloom's ring: light from its inner faces, gaps and underside
      vec2 rd=normalize(vO.xz+1e-5); float inw=max(-dot(rd,vON.xz),0.), tang=abs(dot(vec2(-rd.y,rd.x),vON.xz));
      em+=uGlow*(inw*1.0+tang*.9+max(-vON.y,0.)*.4+.02);
    }
  }
  c+=em;
  float f=exp(-dist*dist*uFogK);
  if(uEmis>.5){ o=vec4(tone(em*f),1.); return; }
  if(uReflPass>.5){ o=vec4(tone(c*f*exp(-vW.y*(uKind==0.?5.:1.25))),1.); return; }
  c=mix(fogC(-Vv),c,f);
  if(uMirror<0.) c*=.9*exp(-vW.y*(uKind==0.?9.:1.5));
  o=vec4(tone(c),1.); }`;
const VS_FLOOR=`#version 300 es
layout(location=0) in vec2 aQ; uniform mat4 uVP; out vec3 vW;
void main(){ vW=vec3(aQ.x*70.,0.,aQ.y*70.); gl_Position=uVP*vec4(vW,1.); }`;
const FS_FLOOR=GLSL_COMMON+`
in vec3 vW; uniform vec3 uCam; uniform float uKey, uFogK, uRA, uRB, uFleet, uReflOn; uniform vec4 uMac[6]; uniform vec3 uMacG[6]; uniform vec2 uRes, uFeP; uniform vec4 uFreeP; uniform float uMaskK; uniform sampler2D uRefl; out vec4 o;
float ln(float r, float R, float w){return clamp(1.-abs(r-R)/w,0.,1.);}
void main(){ vec2 p=vW.xz; float r=length(p); vec3 Vv=normalize(uCam-vW);
  vec3 c=vec3(.006,.007,.009)+vec3(.040,.043,.052)*exp(-r*r/9.)*uKey;
  float w=fwidth(r)*1.1+.004;
  float rings=ln(r,1.9,w)*.5+ln(r,uRA,w)*.7+ln(r,uRB,w)*.7+ln(r,5.8,w)*.35;
  float a=atan(p.y,p.x), sp=abs(fract(a/6.2832*36.+.5)-.5)*r*6.2832/36.;
  rings+=clamp(1.-sp/w,0.,1.)*.35*smoothstep(1.9,2.1,r)*smoothstep(5.8,5.6,r);
  vec2 fc=gl_FragCoord.xy; float mk=mix(1.,smoothstep(uFreeP.x,uFreeP.x+uFeP.x,fc.x)*smoothstep(uFreeP.z,uFreeP.z-uFeP.x,fc.x)*smoothstep(uFreeP.y,uFreeP.y+uFeP.y,fc.y)*smoothstep(uFreeP.w,uFreeP.w-uFeP.y,fc.y),uMaskK);
  c+=vec3(.060,.066,.085)*rings*uFleet*mk;
  float sh=1.; vec3 g=vec3(0.);
  for(int i=0;i<6;i++){ if(uMac[i].w<.5) continue; float s=uMac[i].z; float sd=sdBox(p-uMac[i].xy,vec2(s),.30*s)/s; float e=max(sd,0.);
    sh*=mix(.12,1.,smoothstep(-.05,1.25,sd))*mix(.30,1.,smoothstep(-.03,.20,sd));                    // wide soft shadow, tight dark line at the base
    g+=uMacG[i]*(exp(-e*2.6)*.20+exp(-e*14.)*.35); }
  c=c*sh+g;
  float dist=length(uCam-vW), f=exp(-dist*dist*uFogK), dth=(hash(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))-.5)/255.*1.6;
  float glz=smoothstep(.7,.05,Vv.y);
  c=mix(fogC(-Vv),c,f);
  if(uReflOn>.5){ vec3 t=tone(c)+texture(uRefl,gl_FragCoord.xy/uRes).rgb*mix(.30,.62,glz)*f; o=vec4(t+dth,1.); }
  else o=vec4(tone(c)+dth,mix(1.,mix(.90,.60,glz),f)); }`;
const VS_FX=`#version 300 es
layout(location=0) in vec2 aQ; layout(location=1) in vec3 iP; layout(location=2) in vec4 iS; layout(location=3) in vec4 iC;
uniform mat4 uVP; uniform vec3 uRight, uUp; uniform float uMaskK; uniform vec4 uFree; uniform vec2 uFe; out vec2 vQ; out vec4 vS; out vec4 vC;
void main(){ vec3 p; if(iS.z<.5) p=iP+uRight*aQ.x*iS.x+uUp*aQ.y*iS.y; else if(iS.z<2.5) p=iP+vec3(aQ.x*iS.x,0.,aQ.y*iS.y);
  else p=iP+normalize(vec3(uRight.x,0.,uRight.z))*aQ.x*iS.x+vec3(0.,aQ.y*iS.y,0.);
  vQ=aQ; vS=iS; vC=iC;
  if(uMaskK>0.){ vec4 cc=uVP*vec4(iP,1.); vec2 n=cc.xy/max(cc.w,.001); vC.a*=mix(1.,smoothstep(uFree.x,uFree.x+uFe.x,n.x)*smoothstep(uFree.z,uFree.z-uFe.x,n.x)*smoothstep(uFree.y,uFree.y+uFe.y,n.y)*smoothstep(uFree.w,uFree.w-uFe.y,n.y),uMaskK); }
  gl_Position=uVP*vec4(p,1.); }`;
const FS_FX=GLSL_COMMON+`
in vec2 vQ; in vec4 vS; in vec4 vC; uniform float uGain; out vec4 o;
void main(){ float a;
  if(vS.z<1.5){ a=max(exp(-dot(vQ,vQ)*4.5)-.011,0.); }                                   // soft glow (billboard or on the floor)
  else if(vS.z<2.5){ float d=sdBox(vQ*vS.xy,vS.xy,.045*min(1.,vS.x*4.)); float px=fwidth(d);              // light panel with an edge
    a=smoothstep(px,-px,d)*vS.w+smoothstep(px*1.6,0.,abs(d+px*1.2))*.95; }
  else { a=exp(-vQ.x*vQ.x*7.)*smoothstep(1.,.5,abs(vQ.y))*(.80+.20*sin(vQ.y*3.+vS.w)); }  // beam: smooth, with a slow pulse travelling down
  o=vec4(pow(vC.rgb*a*vC.a*uGain,vec3(1./1.6)),1.); }`;
const VS_QUAD=`#version 300 es
layout(location=0) in vec2 aQ; out vec2 vUV; void main(){ vUV=aQ*.5+.5; gl_Position=vec4(aQ,0.,1.); }`;
const FS_BG=GLSL_COMMON+`
in vec2 vUV; uniform vec3 uRight, uUp, uFwd; uniform vec4 uPI; out vec4 o;
void main(){ vec2 n=vUV*2.-1.; vec3 d=normalize(uFwd+uRight*((n.x-uPI.z)*uPI.x)+uUp*((n.y-uPI.w)*uPI.y));
  o=vec4(tone(fogC(d))+(hash(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))-.5)/255.*1.6,1.); }`;
const FS_BLUR=`#version 300 es
precision highp float; in vec2 vUV; uniform sampler2D uT; uniform vec2 uDir; out vec4 o;
void main(){ vec3 c=texture(uT,vUV).rgb*.227027; c+=(texture(uT,vUV+uDir*1.3846).rgb+texture(uT,vUV-uDir*1.3846).rgb)*.316216; c+=(texture(uT,vUV+uDir*3.2308).rgb+texture(uT,vUV-uDir*3.2308).rgb)*.070270; o=vec4(c,1.); }`;
const FS_COMP=`#version 300 es
precision highp float; in vec2 vUV; uniform sampler2D uA, uB, uC; uniform vec3 uK; out vec4 o;
void main(){ o=vec4(texture(uA,vUV).rgb*uK.x+texture(uB,vUV).rgb*uK.y+texture(uC,vUV).rgb*uK.z,1.); }`;

function roundedBox(hx,hz,h,Rc,rt,rb,cs,fs){
  const per=[], prof=[], v=[], ix=[]; const cor=[[1,1],[-1,1],[-1,-1],[1,-1]];
  for(let k=0;k<4;k++) for(let j=0;j<=cs;j++){const a=(k+j/cs)*Math.PI/2; per.push({cx:cor[k][0]*(hx-Rc),cz:cor[k][1]*(hz-Rc),nx:Math.cos(a),nz:Math.sin(a)});}
  for(let j=0;j<=fs;j++){const f=-Math.PI/2+j/fs*Math.PI/2; prof.push({d:rb*(1-Math.cos(f)),y:rb+rb*Math.sin(f),s:Math.cos(f),u:Math.sin(f)});}
  for(let j=0;j<=fs;j++){const f=j/fs*Math.PI/2; prof.push({d:rt*(1-Math.cos(f)),y:h-rt+rt*Math.sin(f),s:Math.cos(f),u:Math.sin(f)});}
  const np=per.length;
  for(const q of prof) for(const p of per) v.push(p.cx+p.nx*(Rc-q.d),q.y,p.cz+p.nz*(Rc-q.d), p.nx*q.s,q.u,p.nz*q.s);
  for(let j=0;j<prof.length-1;j++) for(let i=0;i<np;i++){const a=j*np+i,b=j*np+(i+1)%np,c=a+np,d=b+np; ix.push(a,b,c,b,d,c);}
  const base=(prof.length-1)*np, ctr=v.length/6; v.push(0,h,0,0,1,0); for(let i=0;i<np;i++) ix.push(base+i,base+(i+1)%np,ctr);
  return {v:new Float32Array(v),i:new Uint16Array(ix)};
}
function torus(Rm,r,a,b){const v=[],ix=[]; for(let i=0;i<=a;i++){const u=i/a*6.2832; for(let j=0;j<=b;j++){const w=j/b*6.2832, cx=Math.cos(u),cz=Math.sin(u); v.push((Rm+r*Math.cos(w))*cx,r*Math.sin(w),(Rm+r*Math.cos(w))*cz,Math.cos(w)*cx,Math.sin(w),Math.cos(w)*cz);}}
  for(let i=0;i<a;i++) for(let j=0;j<b;j++){const p=i*(b+1)+j,q=p+b+1; ix.push(p,q,p+1,p+1,q,q+1);} return {v:new Float32Array(v),i:new Uint16Array(ix)};}
// a ring cut into box-section segments with gaps between them
function segRing(Rm,hw,hh,n,gap,steps){ const v=[],ix=[]; const quad=(p,nr)=>{const b=v.length/6; for(const q of p) v.push(q[0],q[1],q[2],nr[0],nr[1],nr[2]); ix.push(b,b+1,b+2,b,b+2,b+3);};
  const P=(u,r,y)=>[Math.cos(u)*r,y,Math.sin(u)*r], ri=Rm-hw, ro=Rm+hw;
  for(let s=0;s<n;s++){ const a0=(s+gap/2)/n*6.2832, a1=(s+1-gap/2)/n*6.2832;
    for(let k=0;k<steps;k++){ const u0=a0+(a1-a0)*k/steps, u1=a0+(a1-a0)*(k+1)/steps, um=(u0+u1)/2, cm=Math.cos(um), sm=Math.sin(um);
      quad([P(u0,ri,hh),P(u1,ri,hh),P(u1,ro,hh),P(u0,ro,hh)],[0,1,0]); quad([P(u0,ri,-hh),P(u0,ro,-hh),P(u1,ro,-hh),P(u1,ri,-hh)],[0,-1,0]);
      quad([P(u0,ro,-hh),P(u0,ro,hh),P(u1,ro,hh),P(u1,ro,-hh)],[cm,0,sm]); quad([P(u0,ri,-hh),P(u1,ri,-hh),P(u1,ri,hh),P(u0,ri,hh)],[-cm,0,-sm]); }
    for(const e of [[a0,-1],[a1,1]]){ const u=e[0]; quad([P(u,ri,-hh),P(u,ro,-hh),P(u,ro,hh),P(u,ri,hh)],[-Math.sin(u)*e[1],0,Math.cos(u)*e[1]]); } }
  return {v:new Float32Array(v),i:new Uint16Array(ix)}; }

// a small picture of the room the metal reflects: soft boxes above and to the sides, the hall's columns, and the same lights dimmer in the glossy floor.
// Brightness is stored as a square root so the dark end keeps its detail.
function makeEnv(){ const c=document.createElement('canvas'); c.width=512; c.height=256; const g=c.getContext('2d');
  const E=(x)=>Math.round(Math.sqrt(Math.min(1,Math.max(0,x)/8))*255), col=(r,gg,b,a)=>`rgba(${E(r)},${E(gg)},${E(b)},${a==null?1:a})`;
  const u=(az)=>(((az/6.2832+.5)%1)+1)%1*512, v=(el)=>(.5-el/Math.PI)*256;
  const gr=g.createLinearGradient(0,0,0,256); [[0,.10,.105,.12],[.40,.055,.06,.072],[.495,.095,.10,.125],[.515,.030,.032,.038],[1,.008,.009,.011]].forEach(q=>gr.addColorStop(q[0],col(q[1],q[2],q[3]))); g.fillStyle=gr; g.fillRect(0,0,512,256);
  for(let i=0;i<13;i++){ const x=u(3.6+(i-6)*.29); for(const o of [-512,0,512]){ g.fillStyle=col(.012,.013,.016); g.fillRect(x+o-3,v(.46),6,v(0)-v(.46)); } }
  const blob=(az,el,ra,re,r,gg,b,hard)=>{ for(const k of [1,-1]) for(const o of [-512,0,512]){ const m=k>0?1:.30; g.save(); g.translate(u(az)+o,v(el*k)); g.scale(ra/6.2832*512,re/Math.PI*256);
    const q=g.createRadialGradient(0,0,0,0,0,1); q.addColorStop(0,col(r*m,gg*m,b*m)); q.addColorStop(hard,col(r*m,gg*m,b*m)); q.addColorStop(1,col(r*m,gg*m,b*m,0)); g.fillStyle=q; g.beginPath(); g.arc(0,0,1,0,6.3); g.fill(); g.restore(); } };
  blob(.52,1.15,1.0,.40,5.5,5.3,5.0,.6);        // big soft box overhead
  blob(-.80,.50,.24,.50,2.4,2.4,2.5,.7);        // tall soft box, front left
  blob(.66,.17,.75,.10,1.0,1.1,1.35,.75);       // long strip light, front right
  blob(2.55,.24,.42,.30,.55,.75,1.4,.5);        // cool rim, back right
  blob(-2.60,.22,.50,.30,.35,.50,.95,.4);       // cool rim, back left
  return c; }
function hallMesh(){ const v=[],ix=[]; const quad=(p,nr)=>{const b=v.length/6; for(const q of p) v.push(q[0],q[1],q[2],nr[0],nr[1],nr[2]); ix.push(b,b+1,b+2,b,b+2,b+3);};
  const P=(az,r,y)=>[Math.sin(az)*r,y,Math.cos(az)*r];
  const arc=(Rm,hw,y0,y1,a0,a1,st)=>{ const ri=Rm-hw, ro=Rm+hw;
    for(let k=0;k<st;k++){ const u0=a0+(a1-a0)*k/st, u1=a0+(a1-a0)*(k+1)/st, um=(u0+u1)/2, n=[Math.sin(um),0,Math.cos(um)];
      quad([P(u0,ri,y1),P(u1,ri,y1),P(u1,ro,y1),P(u0,ro,y1)],[0,1,0]); quad([P(u0,ri,y0),P(u1,ri,y0),P(u1,ro,y0),P(u0,ro,y0)],[0,-1,0]);
      quad([P(u0,ri,y0),P(u1,ri,y0),P(u1,ri,y1),P(u0,ri,y1)],[-n[0],0,-n[2]]); quad([P(u0,ro,y0),P(u1,ro,y0),P(u1,ro,y1),P(u0,ro,y1)],n); }
    for(const e of [[a0,-1],[a1,1]]){ const a=e[0]; quad([P(a,ri,y0),P(a,ro,y0),P(a,ro,y1),P(a,ri,y1)],[Math.cos(a)*e[1],0,-Math.sin(a)*e[1]]); } };
  const colm=(az,Rm,hw,h)=>{ const w=(k)=>hw*k/Rm; arc(Rm,hw*1.45,0,.34,az-w(1.45),az+w(1.45),1); arc(Rm,hw,.34,h-.36,az-w(1),az+w(1),1); arc(Rm,hw*1.45,h-.36,h,az-w(1.45),az+w(1.45),1); };
  const A0=3.6;                                                  // behind the scene as the camera sees it
  for(let i=0;i<13;i++) colm(A0+(i-6)*.29,12,.30,6.0); arc(12,.46,6.0,6.62,A0-6.35*.29,A0+6.35*.29,52);
  for(let i=0;i<16;i++) colm(A0+(i-7.5)*.225,17.5,.42,9.4); arc(17.5,.62,9.4,10.25,A0-7.85*.225,A0+7.85*.225,52);
  arc(10.3,.45,0,.20,A0-2.15,A0+2.15,64); arc(15.4,.55,0,.46,A0-1.95,A0+1.95,64);
  return {v:new Float32Array(v),i:new Uint16Array(ix)}; }

function initGL(){
  gl=cv.getContext('webgl2',{antialias:true,alpha:false,powerPreference:'low-power',preserveDrawingBuffer:false}); if(!gl) return false;
  const sh=(t,s)=>{const x=gl.createShader(t); gl.shaderSource(x,s); gl.compileShader(x); if(!gl.getShaderParameter(x,gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(x)); return x;};
  const prog=(vs,fs)=>{const p=gl.createProgram(); gl.attachShader(p,sh(gl.VERTEX_SHADER,vs)); gl.attachShader(p,sh(gl.FRAGMENT_SHADER,fs)); gl.linkProgram(p); if(!gl.getProgramParameter(p,gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    const u={}; const n=gl.getProgramParameter(p,gl.ACTIVE_UNIFORMS); for(let i=0;i<n;i++){const nm=gl.getActiveUniform(p,i).name.replace('[0]',''); u[nm]=gl.getUniformLocation(p,nm);} return {p,u};};
  try{ R={metal:prog(VS_METAL,FS_METAL),floor:prog(VS_FLOOR,FS_FLOOR),fx:prog(VS_FX,FS_FX),bg:prog(VS_QUAD,FS_BG)}; }catch(e){ console.warn('WebGL shaders failed, using the 2D still',e); gl=null; return false; }
  // bloom and the soft floor reflection need two more small programs and five off-screen buffers; without them the scene still draws
  try{ R.blur=prog(VS_QUAD,FS_BLUR); R.comp=prog(VS_QUAD,FS_COMP); R.post=true; }catch(e){ console.warn('Bloom unavailable',e); R.post=false; }
  const buf=(d,t,use)=>{const b=gl.createBuffer(); gl.bindBuffer(t||gl.ARRAY_BUFFER,b); gl.bufferData(t||gl.ARRAY_BUFFER,d,use||gl.STATIC_DRAW); return b;};
  const meshVAO=(m,inst)=>{const vao=gl.createVertexArray(); gl.bindVertexArray(vao); buf(m.v); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0,3,gl.FLOAT,false,24,0); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1,3,gl.FLOAT,false,24,12);
    const ib=buf(inst,gl.ARRAY_BUFFER,gl.DYNAMIC_DRAW); for(const l of [2,3]){gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l,4,gl.FLOAT,false,32,(l-2)*16); gl.vertexAttribDivisor(l,1);}
    buf(m.i,gl.ELEMENT_ARRAY_BUFFER); gl.bindVertexArray(null); return {vao,n:m.i.length,ib,count:inst.length/8};};
  // quiet depth that is not data: a few dust motes in the air (the hall itself is built in hallMesh)
  let sd=4242; const rnd=()=>{sd=(sd*16807)%2147483647; return sd/2147483647;};
  const dust=[]; for(let i=0;i<150;i++){ const a=rnd()*6.2832, r=2.4+rnd()*11, y=.3+rnd()*5.2, z=.014+rnd()*.022; dust.push(Math.sin(a)*r,y,Math.cos(a)*r, z,z,0,0, .62,.70,.92,.05+rnd()*.13); }
  R.fleet=meshVAO(roundedBox(1,1,HERO.h,.30,.07,.03,5,2),new Float32Array(8));
  R.hero=meshVAO(roundedBox(1,1,HERO.h,.30,.034,.018,16,7),new Float32Array([0,0,0,1,0,0,0,0]));
  R.pil=meshVAO(hallMesh(),new Float32Array([0,0,0,1,0,0,0,0]));
  R.env=gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D,R.env); gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA,gl.RGBA,gl.UNSIGNED_BYTE,makeEnv()); gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR_MIPMAP_LINEAR); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.REPEAT); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE); gl.bindTexture(gl.TEXTURE_2D,null);
  const one=()=>new Float32Array([0,0,0,1,0,0,0,0]);
  R.hub=[{o:meshVAO(segRing(.86,.085,.042,12,.16,5),one()),w:.12},{o:meshVAO(segRing(.56,.028,.026,3,.34,14),one()),w:-.42},{o:meshVAO(torus(1.06,.011,72,6),one()),w:0},{o:meshVAO(torus(.33,.02,40,6),one()),w:0}];
  const quad=new Float32Array([-1,-1,1,-1,-1,1,1,1]);
  R.quadVAO=gl.createVertexArray(); gl.bindVertexArray(R.quadVAO); buf(quad); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);
  const fxVAO=(data,use)=>{const vao=gl.createVertexArray(); gl.bindVertexArray(vao); buf(quad); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0,2,gl.FLOAT,false,0,0);
    const b=buf(data,gl.ARRAY_BUFFER,use); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1,3,gl.FLOAT,false,44,0); gl.vertexAttribDivisor(1,1);
    gl.enableVertexAttribArray(2); gl.vertexAttribPointer(2,4,gl.FLOAT,false,44,12); gl.vertexAttribDivisor(2,1); gl.enableVertexAttribArray(3); gl.vertexAttribPointer(3,4,gl.FLOAT,false,44,28); gl.vertexAttribDivisor(3,1);
    gl.bindVertexArray(null); return {vao,b,n:data.length/11};};
  R.pools=fxVAO(new Float32Array(11),gl.DYNAMIC_DRAW); R.halos=fxVAO(new Float32Array(11),gl.DYNAMIC_DRAW); R.dust=fxVAO(new Float32Array(dust),gl.STATIC_DRAW);
  R.dynData=new Float32Array(11*160); R.dyn=fxVAO(R.dynData,gl.DYNAMIC_DRAW); R.fb=null;
  fillRings();
  return true;
}
// one small Mac per other machine, facing the middle, its lamp lit when busy: refilled when the counts change
function fillRings(){ if(!gl||!R) return; const fleet=[], pools=[], halos=[];
  for(const Rg of [RA,RB]) for(const q of Rg.pts){ const k=Rg.s/MINI; if(q.me){ pools.push(q.p[0],.006,q.p[2], .09,.09,2,0, 1,1,1,.6); continue; }
    const c=q.on?Rg.col:[0,0,0]; fleet.push(q.p[0],0,q.p[2],Rg.s, Math.atan2(-q.p[0],-q.p[2]),c[0],c[1],c[2]);
    if(q.on){ pools.push(q.p[0],.006,q.p[2], .27*k,.27*k,1,0, c[0],c[1],c[2],.13); halos.push(q.p[0],Rg.s*HERO.h+.02,q.p[2], .09*k,.09*k,0,0, c[0],c[1],c[2],.30); } }
  const put=(b,a)=>{ gl.bindBuffer(gl.ARRAY_BUFFER,b); gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(a),gl.DYNAMIC_DRAW); };
  put(R.fleet.ib,fleet); R.fleet.count=fleet.length/8; put(R.pools.b,pools); R.pools.n=pools.length/11; put(R.halos.b,halos); R.halos.n=halos.length/11; gl.bindBuffer(gl.ARRAY_BUFFER,null); }
// off-screen buffers at a quarter and an eighth of the canvas; if any is not usable, bloom and the soft reflection switch off
function allocPost(){ if(!gl||!R||!R.post) return; const w4=Math.max(8,cv.width>>2), h4=Math.max(8,cv.height>>2), w8=Math.max(4,w4>>1), h8=Math.max(4,h4>>1), w16=Math.max(2,w8>>1), h16=Math.max(2,h8>>1);
  if(R.fb&&R.fb.w===w4&&R.fb.h===h4) return;
  if(R.fb) for(const t of R.fb.all){ gl.deleteTexture(t.tex); gl.deleteFramebuffer(t.fbo); if(t.rb) gl.deleteRenderbuffer(t.rb); }
  const mk=(w,h,depth)=>{ const tex=gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D,tex); gl.texImage2D(gl.TEXTURE_2D,0,gl.RGBA8,w,h,0,gl.RGBA,gl.UNSIGNED_BYTE,null);
    gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
    const fbo=gl.createFramebuffer(); gl.bindFramebuffer(gl.FRAMEBUFFER,fbo); gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,tex,0); let rb=null;
    if(depth){ rb=gl.createRenderbuffer(); gl.bindRenderbuffer(gl.RENDERBUFFER,rb); gl.renderbufferStorage(gl.RENDERBUFFER,gl.DEPTH_COMPONENT16,w,h); gl.framebufferRenderbuffer(gl.FRAMEBUFFER,gl.DEPTH_ATTACHMENT,gl.RENDERBUFFER,rb); }
    return {tex,fbo,rb,w,h,ok:gl.checkFramebufferStatus(gl.FRAMEBUFFER)===gl.FRAMEBUFFER_COMPLETE}; };
  const refl=mk(w4,h4,true), bl=mk(w4,h4,true), tmp=mk(w4,h4,false), c8=mk(w8,h8,false), d8=mk(w8,h8,false), e16=mk(w16,h16,false), f16=mk(w16,h16,false);
  gl.bindFramebuffer(gl.FRAMEBUFFER,null); gl.bindTexture(gl.TEXTURE_2D,null);
  R.fb={w:w4,h:h4,refl,bl,tmp,c8,d8,e16,f16,all:[refl,bl,tmp,c8,d8,e16,f16]};
  if(!R.fb.all.every(t=>t.ok)){ console.warn('Bloom buffers not usable; drawing without bloom'); R.post=false; }
}
function drawGL(){
  const m=matrices(cam,cam.ox,cam.oy); VP=m.vp; EYE=m.eye; RIGHT=m.right; UP=m.up;
  const anyHot=MACS.some((_,i)=>hot(i)), allDim=MACS.every((_,i)=>ms(i).dim), key=anyHot?(MULTI?.72:.42):1, close=Math.min(1,Math.max(0,(fitD-cam.dist)/(fitD*.4))), fleetK=1-.45*close, post=!!(R.post&&R.fb);
  const L=MACS.map((_,i)=>macLight(i)), hubC=allDim?[.35,.35,.38]:anyHot&&!MULTI?COL.hot:L.some((l,i)=>ms(i).slot>=0)&&!MULTI?COL.sb:MULTI?[.66,.64,1]:COL.inf, hubG=hubC.map(x=>x*(anyHot&&!MULTI?.5:.5+.35*pulseM[0])/Math.pow(HS,2.3));
  const fogK=1/(Math.max(fitD,14)*Math.max(fitD,14)*3.2), haze=anyHot&&!MULTI?[.0060,.0044,.0042]:[.0042,.0052,.0080];
  const maskK=Math.min(1,Math.max(0,(close-.15)/.5)), freeN=[FX0/W*2-1,1-2*FY1/H,FX1/W*2-1,1-2*FY0/H], feN=[88/W,88/H], hallC=(anyHot&&!MULTI?[.021,.014,.013]:[.013,.016,.022]);
  // ---- lights that change every frame: panels over each Mac, beams, Darkbloom's core, sparks
  const d=R.dynData; let n=0; const put=(x,y,z,sx,sy,mode,par,c,a)=>{ if(n>=160) return; d[n*11]=x; d[n*11+1]=y; d[n*11+2]=z; d[n*11+3]=sx; d[n*11+4]=sy; d[n*11+5]=mode; d[n*11+6]=par; d[n*11+7]=c[0]; d[n*11+8]=c[1]; d[n*11+9]=c[2]; d[n*11+10]=a; n++; };
  const looks=MACS.map((_,i)=>bayLook(i));
  MACS.forEach((mc,i)=>{ const s=mc.s, top=macTop(mc), h=hot(i), lk=ms(i).link, bc=L[i].beam;
    mc.bays.forEach((b,k)=>{ const B=looks[i][k]; if(!B.e) return; const y=(HERO.h+.17+(B.lift||0))*s; put(mc.x+b[0]*s,y,mc.z+b[1]*s,b[2]*s,b[3]*s,2,B.i*.20,B.c,B.e); if(B.i>.2) put(mc.x+b[0]*s,y+.2*s,mc.z+b[1]*s,b[2]*1.4*s,.45*s,0,0,B.c,B.i*(post?.05:.12)); });
    if(!lk){ const brk=brkY(mc); put(mc.x,(HUB_Y+brk+.45)/2,mc.z,.10,(HUB_Y-brk-.45)/2,3,time*2.2,bc,.42+.12*Math.sin(time*3.)); put(mc.x,brk,mc.z,.15,.15,0,0,bc,.5+.35*Math.sin(time*5)); }
    else put(mc.x,(HUB_Y+top)/2,mc.z,.16*Math.sqrt(s),(HUB_Y-top)/2,3,time*2.2,bc,h?.05:ms(i).slot>=0?.20:.11+.2*pulseM[i]);
    if(pulseM[i]>0) put(mc.x,(HERO.h+.25)*s,mc.z+.42*s,(1.5*pulseM[i]+.4)*s,(pulseM[i]+.3)*s,0,0,COL.inf,.3*pulseM[i]); });
  put(0,HUB_Y,0,1.5*HS,1.5*HS,1,0,hubC,.08/(HS*HS)); put(0,HUB_Y-.03,0,.30*HS,.30*HS,1,0,hubC,.32/(HS*HS*HS)); put(0,HUB_Y-.02,0,.4,.4,0,0,hubC,.16);
  for(const k of sparks){ for(let j=0;j<5;j++){const t=k.t-j*.028; if(t<0) break; const q=bez(k.a,k.b,k.c,t), z=(k.mine>=0?.10:.055)*(1-j*.17); put(q[0],q[1],q[2],z,z,0,0,j?k.col:[1,1,1],(k.mine>=0?1.2:.75*(1-Math.min(1,close*2.5)))*(1-j*.2)); } }
  gl.bindBuffer(gl.ARRAY_BUFFER,R.dyn.b); gl.bufferSubData(gl.ARRAY_BUFFER,0,d,0,n*11);
  for(const hb of R.hub){ gl.bindBuffer(gl.ARRAY_BUFFER,hb.o.ib); gl.bufferSubData(gl.ARRAY_BUFFER,0,new Float32Array([0,HUB_Y,0,HS,time*hb.w,0,0,0])); }
  // ---- helpers
  const M=R.metal, X=R.fx, CW=cv.width, CH=cv.height;
  const useMetal=(mirror,refl,emis)=>{ gl.useProgram(M.p); gl.uniformMatrix4fv(M.u.uVP,false,VP); gl.uniform3fv(M.u.uCam,EYE); gl.uniform3fv(M.u.uHaze,haze); gl.uniform1f(M.u.uFogK,fogK); gl.uniform1f(M.u.uKey,key);
    gl.uniform1f(M.u.uFleet,fleetK); gl.uniform1f(M.u.uMaskK,0); gl.uniform4fv(M.u.uFree,freeN); gl.uniform2fv(M.u.uFe,feN); gl.uniform3fv(M.u.uHall,hallC); gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D,R.env); gl.uniform1i(M.u.uEnv,2); gl.activeTexture(gl.TEXTURE0); gl.uniform1f(M.u.uMirror,mirror); gl.uniform1f(M.u.uReflPass,refl); gl.uniform1f(M.u.uEmis,emis); gl.uniform4f(M.u.uOff,0,0,0,1); gl.uniform3fv(M.u.uGlow,hubG); gl.uniform3f(M.u.uLed,0,0,0); gl.uniform1f(M.u.uH,HERO.h); };
  const mesh=(o,kind)=>{ gl.uniform1f(M.u.uKind,kind); gl.uniform1f(M.u.uMaskK,kind===0?maskK:0); gl.bindVertexArray(o.vao); gl.drawElementsInstanced(gl.TRIANGLES,o.n,gl.UNSIGNED_SHORT,0,o.count); };
  const heroes=()=>{ MACS.forEach((mc,i)=>{ gl.uniform4f(M.u.uOff,mc.x,0,mc.z,mc.s); gl.uniform3fv(M.u.uLed,L[i].led); gl.uniform3fv(M.u.uGlow,L[i].glow); gl.uniform4fv(M.u.uBayR,mc.bays.flat()); gl.uniform3fv(M.u.uBayC,looks[i].flatMap(b=>b.c.map(x=>x*b.i*2.2))); mesh(R.hero,1); });
    gl.uniform4f(M.u.uOff,0,0,0,1); gl.uniform3fv(M.u.uGlow,hubG); };
  const hub=()=>{ for(const hb of R.hub) mesh(hb.o,2); };
  const useFx=(gain)=>{ gl.useProgram(X.p); gl.enable(gl.BLEND); gl.blendFunc(gl.ONE,gl.ONE); gl.depthMask(false); gl.uniformMatrix4fv(X.u.uVP,false,VP); gl.uniform3fv(X.u.uRight,RIGHT); gl.uniform3fv(X.u.uUp,UP); gl.uniform1f(X.u.uGain,gain); gl.uniform4fv(X.u.uFree,freeN); gl.uniform2fv(X.u.uFe,feN); };
  const fx=(o,cnt,mk)=>{ gl.uniform1f(X.u.uMaskK,mk?maskK:0); gl.bindVertexArray(o.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP,0,4,cnt==null?o.n:cnt); };
  const target=(t)=>{ gl.bindFramebuffer(gl.FRAMEBUFFER,t?t.fbo:null); gl.viewport(0,0,t?t.w:CW,t?t.h:CH); };
  gl.disable(gl.CULL_FACE); gl.depthFunc(gl.LEQUAL);
  if(post){ const fb=R.fb;
    // 1. the scene mirrored in the floor, small, to be blurred into a soft reflection
    target(fb.refl); gl.clearColor(0,0,0,1); gl.depthMask(true); gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT); gl.enable(gl.DEPTH_TEST); gl.disable(gl.BLEND);
    useMetal(-1,1,0); mesh(R.fleet,0); heroes();
    // 2. only the things that give off light, small, to be blurred into bloom (the Macs are drawn black so they hide what is behind them)
    target(fb.bl); gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
    useMetal(1,0,1); heroes(); hub();
    useFx(2.4*fleetK); fx(R.halos,null,1); gl.uniform1f(X.u.uGain,1); fx(R.dyn,n); gl.depthMask(true);
    // 3. blur both
    gl.disable(gl.DEPTH_TEST); gl.disable(gl.BLEND); gl.useProgram(R.blur.p); gl.bindVertexArray(R.quadVAO); gl.activeTexture(gl.TEXTURE0); gl.uniform1i(R.blur.u.uT,0);
    const blit=(src,dst,dx,dy)=>{ target(dst); gl.bindTexture(gl.TEXTURE_2D,src.tex); gl.uniform2f(R.blur.u.uDir,dx/src.w,dy/src.h); gl.drawArrays(gl.TRIANGLE_STRIP,0,4); };
    blit(fb.refl,fb.tmp,1,0); blit(fb.tmp,fb.refl,0,1);
    blit(fb.bl,fb.tmp,1,0); blit(fb.tmp,fb.bl,0,1); blit(fb.bl,fb.c8,2,0); blit(fb.c8,fb.d8,0,1); blit(fb.d8,fb.c8,2,0); blit(fb.c8,fb.d8,0,2);
    blit(fb.d8,fb.e16,2,0); blit(fb.e16,fb.f16,0,2); blit(fb.f16,fb.e16,2.5,0); blit(fb.e16,fb.f16,0,2.5);   // the widest level gives bright sources a long, soft falloff
    gl.bindTexture(gl.TEXTURE_2D,null);
  }
  // ---- the picture itself
  target(null); gl.depthMask(true); gl.clearColor(.07,.075,.09,1); gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
  gl.disable(gl.DEPTH_TEST); gl.disable(gl.BLEND); gl.depthMask(false);
  const B=R.bg; gl.useProgram(B.p); gl.uniform3fv(B.u.uHaze,haze); gl.uniform3fv(B.u.uRight,m.right); gl.uniform3fv(B.u.uUp,m.up); gl.uniform3fv(B.u.uFwd,m.fwd); gl.uniform4fv(B.u.uPI,m.pi); gl.bindVertexArray(R.quadVAO); gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
  gl.enable(gl.DEPTH_TEST); gl.depthMask(true);
  if(!post){ useMetal(-1,0,0); mesh(R.fleet,0); heroes(); }                 // no buffers: the plain mirrored copy, as before
  const F=R.floor; gl.useProgram(F.p); if(post) gl.disable(gl.BLEND); else { gl.enable(gl.BLEND); gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA); }
  gl.uniformMatrix4fv(F.u.uVP,false,VP); gl.uniform3fv(F.u.uCam,EYE); gl.uniform3fv(F.u.uHaze,haze); gl.uniform1f(F.u.uFogK,fogK); gl.uniform1f(F.u.uKey,key);
  gl.uniform1f(F.u.uRA,RA_R); gl.uniform1f(F.u.uRB,RB_R); gl.uniform1f(F.u.uFleet,fleetK); gl.uniform1f(F.u.uReflOn,post?1:0); gl.uniform2f(F.u.uRes,CW,CH); gl.uniform1f(F.u.uMaskK,maskK); gl.uniform4f(F.u.uFreeP,FX0*DPR,(H-FY1)*DPR,FX1*DPR,(H-FY0)*DPR); gl.uniform2f(F.u.uFeP,44*DPR,44*DPR);
  const um=new Float32Array(24), ug=new Float32Array(18); MACS.forEach((mc,i)=>{ um.set([mc.x,mc.z,mc.s,1],i*4); ug.set(L[i].glow,i*3); }); gl.uniform4fv(F.u.uMac,um); gl.uniform3fv(F.u.uMacG,ug);
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D,post?R.fb.refl.tex:null); gl.uniform1i(F.u.uRefl,0);
  gl.bindVertexArray(R.quadVAO); gl.drawArrays(gl.TRIANGLE_STRIP,0,4); gl.bindTexture(gl.TEXTURE_2D,null);
  gl.disable(gl.BLEND); useMetal(1,0,0); mesh(R.pil,3); mesh(R.fleet,0); heroes(); hub();
  useFx(1); fx(R.pools,null,1); fx(R.dust); if(!post) fx(R.halos,null,1); fx(R.dyn,n);
  if(post){ gl.disable(gl.DEPTH_TEST); gl.useProgram(R.comp.p); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D,R.fb.bl.tex); gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D,R.fb.d8.tex); gl.activeTexture(gl.TEXTURE3); gl.bindTexture(gl.TEXTURE_2D,R.fb.f16.tex);
    gl.uniform1i(R.comp.u.uA,0); gl.uniform1i(R.comp.u.uB,1); gl.uniform1i(R.comp.u.uC,3); gl.uniform3f(R.comp.u.uK,.36,.40,.42); gl.bindVertexArray(R.quadVAO); gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
    gl.bindTexture(gl.TEXTURE_2D,null); gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D,null); gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D,null); }
  gl.depthMask(true); gl.disable(gl.BLEND); gl.bindVertexArray(null);
}
// ---------- fallback: a 2D still of the same scene, drawn with the same camera ----------
let c2=null, g2=null;
function draw2D(){
  if(!c2){ c2=document.createElement('canvas'); c2.id='rm-scene2d'; cv.replaceWith(c2); g2=c2.getContext('2d'); }
  const k=Math.min(2,devicePixelRatio||1); if(c2.width!==Math.round(W*k)){c2.width=Math.round(W*k); c2.height=Math.round(H*k);} g2.setTransform(k,0,0,k,0,0); g2.clearRect(0,0,W,H);
  const m=matrices(cam,cam.ox,cam.oy); VP=m.vp; EYE=m.eye; RIGHT=m.right; UP=m.up; const css=(c,a)=>`rgba(${c.map(x=>Math.round(x*255)).join(',')},${a})`;
  for(const Rg of [RB,RA]) for(const q of Rg.pts){ const on=q.me?false:q.on, z=proj([q.p[0],.05,q.p[2]]); if(camName!=='over'&&(z[0]<FX0+8||z[0]>FX1-8||z[1]<FY0+8||z[1]>FY1-8)) continue; g2.fillStyle=q.me?'rgba(255,255,255,.9)':on?css(Rg.col,.9):'rgba(236,238,242,.22)'; g2.beginPath(); g2.arc(z[0],z[1],q.me?1.5:on?2.2:1.6,0,6.3); g2.fill(); }
  const a=proj([0,HUB_Y,0]);
  MACS.map((mc,i)=>[mc,i]).sort((a,b)=>a[0].z-b[0].z).forEach(([mc,i])=>{ const x=mc.s, h=HERO.h*mc.s, P=(u,y,w)=>proj([mc.x+u,y,mc.z+w]), v=[P(-x,0,-x),P(x,0,-x),P(x,0,x),P(-x,0,x),P(-x,h,-x),P(x,h,-x),P(x,h,x),P(-x,h,x)];
    g2.fillStyle='rgba(20,22,27,.95)'; g2.strokeStyle='rgba(236,238,242,.55)'; g2.lineWidth=1.2;
    for(const f of [[0,1,5,4],[3,0,4,7],[1,2,6,5],[2,3,7,6],[4,5,6,7]]){ g2.beginPath(); f.forEach((j,n)=>n?g2.lineTo(v[j][0],v[j][1]):g2.moveTo(v[j][0],v[j][1])); g2.closePath(); g2.fill(); g2.stroke(); }
    const bl=bayLook(i); mc.bays.forEach((b,k2)=>{ if(!bl[k2].e) return; const q=[[b[0]-b[2],b[1]-b[3]],[b[0]+b[2],b[1]-b[3]],[b[0]+b[2],b[1]+b[3]],[b[0]-b[2],b[1]+b[3]]].map(c=>P(c[0]*mc.s,h+.02,c[1]*mc.s));
      g2.beginPath(); q.forEach((z,j)=>j?g2.lineTo(z[0],z[1]):g2.moveTo(z[0],z[1])); g2.closePath(); g2.fillStyle=css(bl[k2].c,Math.min(.8,bl[k2].i)); g2.fill(); g2.strokeStyle=css(bl[k2].c,.9); g2.stroke(); });
    const t=proj([mc.x,HUB_Y,mc.z]), b=P(0,h,0), bad=!ms(i).link; g2.strokeStyle=bad?css(COL.hot,.9):'rgba(236,238,242,.35)'; if(bad) g2.setLineDash([3,5]); g2.beginPath(); g2.moveTo(t[0],t[1]); g2.lineTo(b[0],b[1]); g2.stroke(); g2.setLineDash([]); });
  const e=proj([.86*HS,HUB_Y,0]), rx=Math.max(14,Math.abs(e[0]-a[0])*1.15); g2.strokeStyle='rgba(236,238,242,.8)'; g2.beginPath(); g2.ellipse(a[0],a[1],rx,rx*.3,0,0,6.3); g2.stroke();
}

// ================= overlay labels, reticle, pay drop =================
let tagW=null, tagFS=0;
const MT=MACS.map((m,i)=>{ const e=document.createElement('div'); e.className='rm-tag mtag '+(MULTI?'c':'l'); $('#rm-mtags').appendChild(e); return e; });
function place(el,p,dx,dy,on){ const q=proj(p), vis=on&&q[2]>0&&q[0]>-50&&q[0]<W+50&&q[1]>-20&&q[1]<H+20; el.classList.toggle('on',!!vis); if(!vis) return;
  let x=q[0]+dx, y=q[1]+dy; if(el.classList.contains('r')) x-=el.offsetWidth; else if(el.classList.contains('c')) x-=el.offsetWidth/2; el.style.transform=`translate(${Math.round(x)}px,${Math.round(y)}px)`; }
function overlay(){
  const ph=isPhone(), close=camName!=='over', over=!close&&camT>.35, F=MACS[focus];
  place(TAG.hub,[RIGHT[0]*1.1*HS,HUB_Y,RIGHT[2]*1.1*HS],36,-8,camName!=='core'&&camName!=='slots');
  const ya=Math.atan2(EYE[0]-cam.t[0],EYE[2]-cam.t[2]);
  // ring captions float above the back of each ring, with a leader down to the ring
  const cap=(el,r,sd,lift,on)=>{const a=ya+Math.PI+sd*.62, g=[Math.sin(a)*r,.08,Math.cos(a)*r], q=proj(g); place(el,g,sd*-(ph?0:10),-lift-12,on);
    return on?`M${q[0].toFixed(1)} ${(q[1]-4).toFixed(1)}V${(q[1]-lift+6).toFixed(1)}h${sd*-8}`:'';};
  const bp=(r,sd)=>{const a=ya+Math.PI+sd*.62; return proj([Math.sin(a)*r,.08,Math.cos(a)*r])[1];}, lift=Math.max(54,H*.085);
  $('#rm-lead-p').setAttribute('d',cap(TAG.ra,RA_R,1,lift+bp(RA_R,1)-bp(RB_R,1),over&&!ph&&RA.n>0)+cap(TAG.rb,RB_R,-1,lift,over&&!ph&&RB.n>0));
  if(!MULTI) place(MT[0],[Math.sin(ya+.75)*1.42,.2,Math.cos(ya+.75)*1.42],ph?30:44,10,over);
  else { const on=over||camName==='link', it=MACS.map((mc,i)=>({i,up:mc.z<0,q:mc.z<0?proj([mc.x,macTop(mc),mc.z-mc.s]):proj([mc.x,0,mc.z+mc.s*1.3])})).sort((a,b)=>a.q[0]-b.q[0]);   // the back row's names stand above it
    if(!tagW){ tagW={full:[],cmp:[]}; MT.forEach((e,i)=>{ e.classList.remove('cmp'); tagW.full[i]=e.offsetWidth; e.classList.add('cmp'); tagW.cmp[i]=e.offsetWidth; e.classList.remove('cmp'); }); tagW.h=MT[0].offsetHeight||26; }
    const fits=(w)=>[false,true].every(up=>{ let e=-1e9; for(const t of it){ if(t.up!==up) continue; if(t.q[0]-w[t.i]/2<e+12) return false; e=t.q[0]+w[t.i]/2; } return true; });
    const cmp=ph||!fits(tagW.full), w=cmp?tagW.cmp:tagW.full, lh=(cmp?tagW.h/2:tagW.h)+2, done=[];
    for(const t of it){ const e=MT[t.i]; e.classList.toggle('on',on&&t.q[2]>0); e.classList.toggle('cmp',cmp); const x0=t.q[0]-w[t.i]/2, x1=x0+w[t.i]; let y=t.up?t.q[1]-lh-6:Math.min(t.q[1]+(ph?6:12),FY1-16-lh);
      for(let k=0;k<4&&done.some(d=>x0<d[1]+10&&x1>d[0]-10&&y<d[3]+2&&y+lh>d[2]-2);k++) y+=lh*(t.up?-.55:.55);      // step down until it is clear of the labels already placed
      done.push([x0,x1,y,y+lh]); e.style.transform=`translate(${Math.round(x0)}px,${Math.round(y)}px)`; } }
  const A0=sel!=null?ALERTS[sel]:null, bays=camName==='core'||camName==='slots', hide0=!!A0&&A0.at==='bay';
  if(bays&&F.slotNames.length>1){ const q1=proj([F.x+F.bays[1][0]*F.s,macTop(F),F.z]), q2=proj([F.x+F.bays[2][0]*F.s,macTop(F),F.z]), fs=(tagFS||(tagFS=parseFloat(getComputedStyle(TAG.b1).fontSize)||10)), sh=Math.hypot(q2[0]-q1[0],q2[1]-q1[1])<fs*8.6+18; if(sh!==slotShort){ slotShort=sh; slotText(); } }
  for(let k=0;k<4;k++){ const b=F.bays[k]; place(TAG['b'+k],[F.x+b[0]*F.s,macTop(F),F.z+b[1]*F.s],0,-7,bays&&camT>.6&&k<=F.slotNames.length&&!(k===0&&hide0)&&!(ph&&k>0&&camName==='core')); }
  const A=A0?MACS[A0.mac]:null, tgt=!A?null:A0.at==='link'?[A.x,ms(A0.mac).link?(HUB_Y+macTop(A))/2:brkY(A),A.z]:A0.at==='slots'?[A.x,macTop(A),A.z-.47*A.s]:A0.at==='mac'?[A.x,HERO.h*.55*A.s,A.z+A.s]:[A.x,macTop(A),A.z+.42*A.s];
  const show=!!tgt;
  ret.classList.toggle('on',show); call.classList.toggle('on',show&&camT>.5);
  if(show){ const q=proj(tgt), core=A0.cam!=='link', sc=ph?.62:1; ret.style.transform=`translate(${Math.round(q[0])}px,${Math.round(q[1])}px) scale(${sc})`;
    const cw=call.offsetWidth||300; let cx=q[0]+104; if(cx+cw>FX1-4) cx=q[0]-104-cw>=FX0?q[0]-104-cw:Math.max(FX0,FX1-4-cw);
    call.style.transform=`translate(${Math.round(cx)}px,${Math.round(q[1]+(core?30:-30))}px)`; }
}
// a paid job: a drop from the Mac to this hour's bar, with what it paid
function payDrop(i,job){ const mc=MACS[i], nb=root.querySelector('.rm-hours button.cur span'+(job.kind==='sb'?'':' + span')); if(!nb||still()) return;
  const a=root.getBoundingClientRect(), s=stage.getBoundingClientRect(), r=nb.getBoundingClientRect(), f=proj([mc.x,HERO.h*.5*mc.s,mc.z+mc.s]);
  const d=document.createElement('div'); d.className='rm-drop'; root.appendChild(d);
  const x0=s.left-a.left+f[0], y0=s.top-a.top+f[1], x1=r.left-a.left+r.width/2, y1=r.top-a.top+r.height/2;
  d.animate([{transform:`translate(${x0}px,${y0}px)`,opacity:0},{transform:`translate(${x0+(x1-x0)*.35}px,${y0+(y1-y0)*.12}px)`,opacity:1,offset:.2},{transform:`translate(${x1}px,${y1}px)`,opacity:1}],{duration:1100,easing:'cubic-bezier(.5,0,.9,.6)'}).onfinish=()=>{d.remove(); if(!dead) landed(x1,y1,nb,job);};
}
function landed(x,y,nb,job){ const i=nb.querySelector('i'); if(i){i.classList.remove('flash'); void i.offsetWidth; i.classList.add('flash');}
  if(!job.label) return; const f=document.createElement('div'); f.className='rm-float'; f.textContent=job.label; f.style.left=(x-62)+'px'; f.style.top=(y-20)+'px'; root.appendChild(f); setTimeout(()=>f.remove(),1700); }

// ================= clock: cheap by design =================
function update(dt){
  time+=dt; sway=Math.sin(time*.06)*.10;
  if(camT<1){ camT=Math.min(1,camT+dt/1.7); const e=camT<.5?4*camT*camT*camT:1-Math.pow(-2*camT+2,3)/2; camApply(e); }
  // a job for another Mac flies out to the rings; it never lands on the side nearest the camera, where it would pass in front of your Macs, and none fly during a close-up
  const ya=Math.atan2(EYE[0],EYE[2]), pick=(Rg)=>{ for(let n=0;n<40;n++){ const q=Rg.pts[Math.floor(Math.random()*Rg.n)]; if(q.me||!q.on||Math.cos(q.a)*Math.sin(ya)+Math.sin(q.a)*Math.cos(ya)>.5) continue; return [q.p[0],MINI*HERO.h,q.p[2]]; } return null; };
  const fly=(Rg)=>{ const to=camName==='over'&&Rg.n&&!MACS.every((_,i)=>ms(i).dim)?pick(Rg):null; if(to) spark(to,Rg.col,-1); };
  netA-=dt; if(netA<=0){netA=1.2; fly(RA);}          // decoration: other Macs' jobs are far too many to draw one by one
  netB-=dt; if(netB<=0){netB=24; fly(RB);}
  MACS.forEach((mc,i)=>{ pulseM[i]=Math.max(0,pulseM[i]-dt*1.5); });
  // your own jobs: one spark for each one paid, spread out until the next look
  jobWait-=dt; if(jobQ.length&&jobWait<=0){ const j=jobQ.shift(), i=j.mac||0, mc=MACS[i]; jobWait=Math.min(1.6,12/(jobQ.length+1)); const b=j.kind==='sb'&&mc.bays[j.slot]?mc.bays[j.slot]:mc.bays[0]; spark([mc.x+b[0]*mc.s,(HERO.h+.2)*mc.s,mc.z+b[1]*mc.s],j.kind==='sb'?COL.sb:COL.inf,i,j); }
  for(let i=sparks.length-1;i>=0;i--){const k=sparks[i]; k.t+=dt*k.v; if(k.t>=1.12){sparks.splice(i,1); if(k.mine>=0){ if(k.job.kind!=='sb') pulseM[k.mine]=1; payDrop(k.mine,k.job); }}}
}
let waiting=false;   // a lost WebGL context usually comes back: hold the last picture meanwhile
function render(){ if(waiting) return; if(gl) drawGL(); else draw2D(); overlay(); }
let running=false, raf=0, last=0, seen=true, dead=false;
function frame(ts){ if(!running||dead) return; raf=requestAnimationFrame(frame);
  const now=performance.now(), busy=camT<1||pulseM.some(p=>p>0)||sparks.some(k=>k.mine>=0)||now-lastInput<4000, fps=busy?30:(now-lastInput>300000?12:20);
  if(ts-last<1000/fps-3) return; const dt=Math.min(.12,(ts-last)/1000||.033); last=ts; update(dt); render(); }
function run(){ if(dead) return; const want=!!gl&&!document.hidden&&seen&&!still(); /* the 2D fallback is a still, redrawn on changes */
  if(want&&!running){running=true; last=performance.now(); raf=requestAnimationFrame(frame);} else if(!want&&running){running=false; cancelAnimationFrame(raf);} if(!want) kick(); }
function kick(){ if(running||dead) return; if(still()||!gl){camT=1; camApply(1);} render(); }   // one still frame when not animating
function size(){ if(dead) return; const s=stage.getBoundingClientRect(); if(!s.width) return; W=s.width; H=s.height; tagW=null; tagFS=0;
  DPR=Math.min(2,devicePixelRatio||1,Math.sqrt(3.0e6/(W*H)));           // cap the pixel ratio and the total pixels drawn
  if(gl){ const w=Math.round(W*DPR), h=Math.round(H*DPR); if(cv.width!==w||cv.height!==h){cv.width=w; cv.height=h;} allocPost(); }
  refit(); render(); }

// ================= from the page =================
const two=(e,b,t)=>{ const h=document.createElement('b'); h.textContent=b; e.replaceChildren(h,document.createTextNode(t)); };
let ringKey='';
function set(v,words){
  v.macs.slice(0,NM).forEach((m,i)=>{ const M=MACS[i]; M.name=m.name; M.modelName=m.modelName; if(m.slots.join()!==M.slotNames.join()) setSlots(M,m.slots);
    M.st={link:m.link!=='down',model:m.model,slot:m.slot,act:m.act,closed:!m.accepting,dim:m.link==='unknown'}; two(MT[i],m.name,words.macs[i]); MT[i].classList.toggle('hot',hot(i)); MT[i].classList.toggle('sb',m.act==='sandbox'&&!hot(i)); MT[i].classList.toggle('inf',m.act==='model'&&!hot(i)); });
  ALERTS=v.alerts; if(sel!=null&&!ALERTS[sel]) sel=null;
  const bm=Math.min(v.net.model?.mine??NM,MACS.filter(m=>m.st.model==='on'&&!m.st.dim).length), bs=MACS.filter(m=>m.st.slot>=0).length, key=JSON.stringify([v.net.model,v.net.sandbox,bm,bs]);
  if(key!==ringKey){ ringKey=key; RA=ringSpec(v.net.model,bm,RA_R,7,.21,COL.inf); RB=ringSpec(v.net.sandbox,bs,RB_R,13,.8,COL.sb); fillRings(); }
  two(TAG.hub,'Darkbloom','hands out the jobs'); two(TAG.ra,'Network · your model',words.ra); two(TAG.rb,'Network · Sandbox',words.rb);
  if(MACS.every(m=>!m.st.link)){ jobQ.length=0; for(let i=sparks.length-1;i>=0;i--) if(sparks[i].mine>=0) sparks.splice(i,1); }
  tagW=null; labels(); kick();
}
function labels(){ const F=MACS[focus], t=ms(focus); TAG.b0.textContent=t.dim?'Model':t.model==='on'?'Model · '+(F.modelName||'loaded'):t.model==='none'?'Model · none loaded':'Model · paused'; TAG.b0.classList.toggle('hot',!t.dim&&t.model==='none'); slotText();
  const a=sel!=null?ALERTS[sel]:null; if(a){ const c=call.children; c[0].textContent=a.title; c[1].textContent=a.short; c[2].innerHTML=a.svg||''; call.classList.toggle('plain',!a.svg); } }
function lookAt(c,s,f=0){ lastInput=performance.now(); sel=s!=null&&ALERTS[s]?s:null; focus=Math.min(f,NM-1); labels(); setCam(c); kick(); }
// at most a dozen waiting: after a gap in the feed the rest aren't replayed
function jobs(list){ for(const j of list) jobQ.push(j); if(jobQ.length>12) jobQ.splice(0,jobQ.length-12); if(still()||!gl||document.hidden) jobQ.length=0; }

const moved=()=>{lastInput=performance.now();};
let lostT=0;
const onLost=(e)=>{ e.preventDefault(); running=false; cancelAnimationFrame(raf); gl=null; R=null; waiting=true; lostT=setTimeout(()=>{ waiting=false; if(!gl&&!dead) render(); },5000); };   // not back after 5 s: the 2D still
const onBack=()=>{ clearTimeout(lostT); if(dead||c2) return; waiting=false; initGL(); size(); run(); };
cv.addEventListener('webglcontextlost',onLost); cv.addEventListener('webglcontextrestored',onBack);
document.addEventListener('visibilitychange',run); mq.addEventListener('change',run); addEventListener('resize',size); addEventListener('pointermove',moved,{passive:true}); addEventListener('pointerdown',moved,{passive:true});
const io=new IntersectionObserver((e)=>{seen=e[e.length-1].isIntersecting; run();}), ro=new ResizeObserver(size);
initGL(); size(); setCam('over'); camT=1; camApply(1); io.observe(stage); ro.observe(stage); run();
return { set, look:lookAt, jobs, refit:()=>{ if(!dead){ refit(); kick(); } },
  destroy:()=>{ dead=true; running=false; cancelAnimationFrame(raf); clearTimeout(lostT); io.disconnect(); ro.disconnect(); cv.removeEventListener('webglcontextlost',onLost); cv.removeEventListener('webglcontextrestored',onBack);
    document.removeEventListener('visibilitychange',run); mq.removeEventListener('change',run); removeEventListener('resize',size); removeEventListener('pointermove',moved); removeEventListener('pointerdown',moved);
    root.querySelectorAll('.rm-drop,.rm-float').forEach(e=>e.remove()); const x=gl&&gl.getExtension('WEBGL_lose_context'); if(x) x.loseContext(); gl=null; stage.innerHTML=''; } };
}
