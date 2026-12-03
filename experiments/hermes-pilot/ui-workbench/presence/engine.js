import {assembly} from './geometry.js';
import {PerspectiveCanvas} from './renderer.js';
const clamp=v=>Math.max(0,Math.min(1,v));
const CONFIG={idle:[0,0,0,0],listening:[0,0,0,0],speaking:[0,0,0,0],processing:[0,0,0,0],engineering:[1,1.02,.17,125],research:[.88,.96,-.12,130],writing:[.65,.82,.08,45],desktop:[0,0,0,0],verifying:[.45,.72,.1,48],waiting:[0,0,0,0]};
export class MechanicalAssembly {
 constructor(canvas){this.a=assembly();this.renderer=new PerspectiveCanvas(canvas,this.a);this.canvas=canvas;this.mode='idle';this.deployment=0;this.rotation=0;this.time=0;this.yaw=0;this.pitch=0;this.spacing=0;this.scale=1;this.poseMode='idle';this.audio=0;this.pulse=0;this.failure=0;this.disposed=false;this.small=false;this.low=false;}
 setMode(mode){if(!CONFIG[mode])mode='idle';if(mode!==this.mode){this.mode=mode;if(mode!=='waiting')this.poseMode=mode}}
 update(dt,{energy=0,pulse=0,quiet=false,low=false,failed=false}={}){if(this.disposed)return false;const a=this.a,target=CONFIG[this.mode],b=1-Math.exp(-dt*7),active=!['idle','listening','speaking','waiting'].includes(this.mode);this.small=this.canvas.width<250;this.low=low;this.audio=energy;this.pulse=pulse;this.time+=dt;if(!quiet&&active)this.rotation+=dt*(this.mode==='engineering'?.12:.075);else if(!quiet&&this.mode!=='waiting')this.rotation+=dt*.008;
  for(const [field,index] of [['deployment',0],['yaw',1],['pitch',2],['spacing',3]])this[field]+=(target[index]-this[field])*b;
  const d=this.deployment,scale=1-d*.23+energy*.025-pulse*.008;this.scale+=(scale-this.scale)*b;a.root.scale.setScalar(this.scale);a.root.rotation.set(this.pitch,this.yaw,-d*.065-(failed?pulse*.008:0));a.line.opacity=.43+d*.2+energy*.17+(this.mode==='processing'?.05:0);a.bright.opacity=.85+energy*.1;a.surface.opacity=d*.085;a.brightFill.opacity=d*.2;a.technical.visible=d<.3;a.ticks.rotation.z=this.mode==='waiting'?a.ticks.rotation.z:this.rotation*.14;a.ticks.visible=d<.84;
  for(let i=0;i<a.parts.length;i++){const p=a.parts[i],extra=i>=5;p.group.visible=!extra||d>.015;p.group.scale.z=.02+d*.98;let z=(i-3)*this.spacing;
   if(this.mode==='writing'&&!quiet){const beat=(this.time*.7)%7;z+=(Math.max(0,1-Math.abs(beat-i)))*22*d}
   p.group.position.z+=(z-p.group.position.z)*b;p.group.rotation.z=this.rotation*(i%2?-.45:.6)+i*.07*d;p.fill.visible=d>.02;p.highlight.rotation.z=this.mode==='waiting'?p.highlight.rotation.z:this.rotation*(i%2?-.4:.3);p.highlight.userData.weight=i%2?2.6:3.3;
  }
  for(let i=0;i<a.accents.length;i++){a.accents[i].rotation.z=this.rotation*(i%2?.65:-.5);a.accents[i].visible=d<.65;a.accents[i].userData.weight=i%2?3:4.3}
  for(let i=0;i<a.detail.length;i++)a.detail[i].visible=d<.35;
  for(let i=0;i<a.boxes.length;i++){const box=a.boxes[i],angle=i/12*Math.PI*2;box.visible=d>.38&&['engineering','verifying','waiting'].includes(this.mode)&&(!this.small&&!low||i%2===0);const r=307+12*d;box.position.set(Math.cos(angle)*r,Math.sin(angle)*r,12+8*d);box.rotation.z=angle-Math.PI/2;box.scale.setScalar(Math.max(.01,d));}
  a.scanner.visible=this.mode==='research'&&d>.15;a.scanner.position.z=quiet?0:(Math.sin(this.time*.85)*330*d);a.scanner.rotation.z=0;
  // Completion/cancellation reuses these same objects and interpolates their Z
  // positions back to the original circle; no scene replacement or long intro.
  this.canvas.parentElement?.style.setProperty('--mechanism-logo-opacity',String(1-clamp((d-.1)/.44)));
  if(failed)a.line.opacity=.38;
  return Math.abs(d-target[0])>.002||Math.abs(this.yaw-target[1])>.002||a.parts.some((p,i)=>Math.abs(p.group.position.z-(i-3)*this.spacing)>.3);
 }
 draw(){this.renderer.render()}
 metrics(){const a=this.a;return {scene_id:this.a.scene.uuid,camera_is_perspective:this.a.camera.isPerspectiveCamera,mode:this.mode,deployment:this.deployment,yaw:this.yaw,pitch:this.pitch,spacing:this.spacing,backend:this.renderer.backend,...this.renderer.stats,parts:a.parts.map(p=>({z:p.group.position.z,depth:22*p.group.scale.z})),geometries:a.geometries.size,materials:a.materials.size,object_count:a.objects.length,logo_opacity:1-clamp((this.deployment-.1)/.44)};}
 dispose(){if(this.disposed)return;this.disposed=true;this.renderer.dispose();this.a.dispose();this.canvas.parentElement?.style.removeProperty('--mechanism-logo-opacity')}
}
