// Presentation only. Background selection is projected once by the existing Broker;
// speech/input have temporary foreground priority and never cancel native work.
export class PresenceState {
 constructor(){this.phase='idle';this.background={mode:'idle',id:null};this.backgroundAt=0;this.interruptedAt=-Infinity;}
 setPhase(phase){this.phase=phase}
 setBackground(value,now){const allowed=['idle','engineering','research','writing','processing','desktop','verifying','waiting'];if(!value||!allowed.includes(value.mode))value={mode:'idle',id:null};if(value.mode!==this.background.mode||value.id!==this.background.id)this.backgroundAt=now;this.background={mode:value.mode,id:typeof value.id==='string'?value.id:null};}
 interrupt(now){this.interruptedAt=now;this.phase='idle'}
 selected(now,input=0,listening=false){
  const background=this.background.mode;
  if(['engineering','research','writing','verifying'].includes(background)&&now-this.backgroundAt>=160)return background;
  if(now-this.interruptedAt<180)return 'idle';
  if(this.phase==='speaking')return 'speaking';
  if(listening&&input>.035)return 'listening';
  const mode=this.background.mode;
  if(this.phase==='thinking'&&['idle','waiting'].includes(mode))return 'processing';
  // A tiny notes update or routine launch gets acknowledgment, not a cinematic intro.
  if(['engineering','research','writing'].includes(mode)&&now-this.backgroundAt<160)return 'idle';
  if(mode!=='idle')return mode;
  if(this.phase==='executing'||this.phase==='verifying')return this.phase==='verifying'?'verifying':'processing';
  if(this.phase==='waiting_approval')return 'waiting';
  return 'idle';
 }
 pending(now){return ['engineering','research','writing'].includes(this.background.mode)&&now-this.backgroundAt<160}
}
