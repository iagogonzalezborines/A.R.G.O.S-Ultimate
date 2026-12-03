import {MechanicalAssembly} from './mechanism.bundle.js';
import {PresenceState} from './presence-state.js';
const clamp=v=>Math.max(0,Math.min(1,Number(v)||0));
export class LivingPresence {
 constructor(canvas){
  this.canvas=canvas;this.mechanism=new MechanicalAssembly(canvas);this.ctx=this.mechanism.renderer.ctx;this.controller=new PresenceState();this.phase='idle';this.mode='idle';this.visible=true;this.energy=0;this.input=0;this.output=0;this.audio={input:{v:0,t:0},output:{v:0,t:0}};this.attentive=false;this.pulse=0;this.pulseKind='accepted';this.last=0;this.frame=0;this.quality='auto';this.reducedQuery=matchMedia('(prefers-reduced-motion: reduce)');this.reduced=this.reducedQuery.matches;this.stats={frames:0,draw_ms:0,draw_ema_ms:0,frame_intervals:[],width:0,height:0};
  this.animate=this.animate.bind(this);this.onVisibility=()=>this.schedule();this.onMotion=()=>{this.reduced=this.reducedQuery.matches;this.schedule()};document.addEventListener('visibilitychange',this.onVisibility);this.reducedQuery.addEventListener('change',this.onMotion);this.observer=new ResizeObserver(()=>this.resize());this.observer.observe(canvas);this.resize();
 }
 resize(){const b=this.canvas.getBoundingClientRect(),ratio=this.quality==='low'?1:Math.min(devicePixelRatio||1,1.5),size=Math.max(80,Math.min(900,Math.ceil(Math.max(b.width,b.height)*ratio)));if(this.canvas.width!==size||this.canvas.height!==size){this.canvas.width=this.canvas.height=size;this.stats.width=this.stats.height=size}this.schedule()}
 setQuality(value){this.quality=['auto','low','quiet'].includes(value)?value:'auto';this.resize()}
 setVisible(value){this.visible=!!value;this.schedule()}
 setPhase(value){if(typeof value!=='string'||this.phase===value)return;this.phase=value;this.controller.setPhase(value);this.canvas.dataset.phase=value;this.schedule()}
 setProcess(value){this.controller.setBackground(value,performance.now());this.schedule()}
 setListening(value){if(this.attentive===!!value)return;this.attentive=!!value;this.schedule()}
 setEnergy(value,channel='output'){if(!this.audio[channel])return;const measured=clamp(value),v=measured<.002?0:measured,quietZero=v===0&&this.audio[channel].v===0&&this[channel]<.002;this.audio[channel]={v,t:performance.now()};if(!quietZero)this.schedule()}
 signal(kind='accepted'){this.pulse=1;this.pulseKind=kind;this.last=0;this.canvas.dataset.signal=kind;if(kind==='interrupted'){this.controller.interrupt(performance.now());this.output=0;this.energy=0;this.audio.output={v:0,t:performance.now()};}this.schedule()}
 schedule(){if(this.disposed)return;if(!this.visible||document.hidden){cancelAnimationFrame(this.frame);this.frame=0;this.last=0;return}if(!this.frame)this.frame=requestAnimationFrame(this.animate)}
 animate(now){this.frame=0;if(!this.visible||document.hidden||this.disposed)return;const quiet=this.reduced||this.quality==='quiet',inputNow=now-this.audio.input.t<260?this.audio.input.v:0,selected=this.controller.selected(now,Math.max(this.input,inputNow),this.attentive),active=['engineering','research','writing','verifying'].includes(selected)||this.energy>.002||inputNow>.002||now-this.audio.output.t<260&&this.audio.output.v>.002,fps=quiet?15:this.quality==='low'?(active?15:2):active?(this.stats.draw_ema_ms>3?30:60):6,elapsed=now-this.last;
  if(this.last&&elapsed<1000/fps-.6){this.schedule();return}const dt=Math.min(.18,this.last?elapsed/1000:.033);if(this.last&&this.stats.frame_intervals.length<300)this.stats.frame_intervals.push(elapsed);this.last=now;
  for(const key of ['input','output']){const a=this.audio[key],target=now-a.t<260?a.v:0;this[key]+=(target-this[key])*(1-Math.exp(-dt*(target>this[key]?18:8)))}
  this.mode=this.controller.selected(now,Math.max(this.input,inputNow),this.attentive);this.mechanism.setMode(this.mode);const target=this.phase==='speaking'?this.output:this.attentive?this.input:0;this.energy+=(target-this.energy)*(1-Math.exp(-dt*14));this.pulse=Math.max(0,this.pulse-dt*3.8);
  const start=performance.now(),settling=this.mechanism.update(dt,{energy:this.energy,pulse:this.pulse,quiet,low:this.quality==='low',failed:this.phase==='error'||this.pulseKind==='failed'&&this.pulse>.01});this.draw();const draw=performance.now()-start;this.stats.frames++;this.stats.draw_ms+=draw;this.stats.draw_ema_ms=this.stats.draw_ema_ms*.8+draw*.2;this.canvas.dataset.energy=this.energy.toFixed(3);this.canvas.dataset.mechanism=this.mode;
  const continuous=!quiet&&this.mode!=='waiting';if(continuous||settling||this.pulse>.001||Math.abs(target-this.energy)>.002||this.controller.pending(now))this.schedule();
 }
 draw(){this.mechanism.draw()}
 metrics(){return {...this.stats,average_draw_ms:this.stats.draw_ms/Math.max(1,this.stats.frames),scheduled:!!this.frame,phase:this.phase,energy:this.energy,input:this.input,output:this.output,quality:this.quality,reduced:this.reduced,visible:this.visible&&!document.hidden,background:this.controller.background,...this.mechanism.metrics()}}
 dispose(){if(this.disposed)return;this.disposed=true;cancelAnimationFrame(this.frame);this.frame=0;this.observer.disconnect();document.removeEventListener('visibilitychange',this.onVisibility);this.reducedQuery.removeEventListener('change',this.onMotion);this.mechanism.dispose()}
}
export {LivingPresence as Orbital};
