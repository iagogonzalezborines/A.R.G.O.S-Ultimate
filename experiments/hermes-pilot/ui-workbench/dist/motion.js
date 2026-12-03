// One motion vocabulary. Geometry and authorization never wait on animation.
export class Motion {
 constructor(origin){this.origin=origin;this.effects=new Set();this.visible=true;this.media=matchMedia('(prefers-reduced-motion: reduce)');this.quality=localStorage.getItem('argos-visual-quality')||'auto';this.onPreference=()=>this.cancel();this.media.addEventListener('change',this.onPreference)}
 get enabled(){return this.visible&&!document.hidden&&!this.media.matches&&!['low','quiet'].includes(this.quality)}
 setQuality(value){this.quality=value;if(!this.enabled)this.cancel()}
 setVisible(value){this.visible=!!value;if(!this.enabled)this.cancel()}
 animate(element,frames,kind='enter'){if(!this.enabled||!element?.isConnected)return Promise.resolve();element.getAnimations().forEach(a=>a.cancel());const effect=element.animate(frames,{duration:kind==='exit'?105:kind==='layout'?145:190,easing:'cubic-bezier(.2,.8,.2,1)',fill:'none'});this.effects.add(effect);const cancel=()=>effect.cancel();effect.finished.catch(()=>{}).finally(()=>{this.effects.delete(effect);element.removeEventListener('pointerdown',cancel)});element.addEventListener('pointerdown',cancel,{once:true});return effect.finished.catch(()=>{})}
 enter(element){const r=element.getBoundingClientRect(),o=this.origin?.()||r,dx=Math.max(-80,Math.min(80,o.x+o.width/2-r.x-r.width/2)),dy=Math.max(-60,Math.min(60,o.y+o.height/2-r.y-r.height/2));return this.animate(element,[{opacity:0,transform:`translate(${dx}px,${dy}px) scale(.965)`},{opacity:1,transform:'none'}])}
 exit(element){return this.animate(element,[{opacity:1,transform:'none'},{opacity:0,transform:'translateY(7px) scale(.985)'}],'exit')}
 layout(element,before){if(!this.enabled)return;const after=element.getBoundingClientRect();if(!after.width||!after.height)return;return this.animate(element,[{transform:`translate(${before.x-after.x}px,${before.y-after.y}px) scale(${before.width/after.width},${before.height/after.height})`},{transform:'none'}],'layout')}
 cancel(){for(const a of this.effects)a.cancel();this.effects.clear()}
 dispose(){this.cancel();this.media.removeEventListener('change',this.onPreference)}
}
