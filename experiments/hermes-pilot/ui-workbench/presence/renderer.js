// Perspective rasterization of Three.js BufferGeometry. Never flat SVG/CSS rotations.
// Keeps the verified software Electron path; no postprocessing, shadow maps or timers.
import {Matrix4} from 'three/src/math/Matrix4.js';
import {Vector3} from 'three/src/math/Vector3.js';
export class PerspectiveCanvas {
 constructor(canvas,assembly){this.canvas=canvas;this.ctx=canvas.getContext('2d',{alpha:true});this.assembly=assembly;this.matrix=new Matrix4();this.view=new Matrix4();this.point=new Vector3();this.buffers=new Map();this.order=assembly.objects.slice();this.backend='three-canvas-perspective';this.disposed=false;this.stats={vertices:0,segments:0,triangles:0,depth_span:0};for(const o of this.order)this.buffers.set(o,new Float32Array(o.geometry.attributes.position.array.length));}
 render(){if(this.disposed)return;const a=this.assembly,c=this.ctx,n=this.canvas.width;this.stats={vertices:0,segments:0,triangles:0,depth_span:0};a.scene.updateMatrixWorld();a.camera.updateMatrixWorld();this.view.multiplyMatrices(a.camera.projectionMatrix,a.camera.matrixWorldInverse);c.clearRect(0,0,n,n);c.lineCap='butt';c.lineJoin='round';let minZ=Infinity,maxZ=-Infinity;
  // Stable painter ordering of whole mechanical components; translucent technical
  // surfaces deliberately reveal inner parts rather than pretending to be solid CAD.
  for(const o of this.order)o.userData.cameraZ=o.matrixWorld.elements[14];this.order.sort((x,y)=>x.userData.cameraZ-y.userData.cameraZ);
  for(const o of this.order){let visible=o.visible;for(let p=o.parent;p&&visible;p=p.parent)visible=p.visible;if(!visible)continue;const material=o.material;if(material.opacity<.001)continue;const vertices=o.geometry.attributes.position.array,p=this.buffers.get(o);this.matrix.multiplyMatrices(this.view,o.matrixWorld);for(let i=0;i<vertices.length;i+=3){this.point.set(vertices[i],vertices[i+1],vertices[i+2]).applyMatrix4(this.matrix);p[i]=(this.point.x+1)*n/2;p[i+1]=(1-this.point.y)*n/2;p[i+2]=this.point.z}this.stats.vertices+=vertices.length/3;const z=o.matrixWorld.elements[14];minZ=Math.min(minZ,z);maxZ=Math.max(maxZ,z);c.globalAlpha=material.opacity;c.strokeStyle=c.fillStyle='#'+material.color.getHexString();c.lineWidth=Math.max(.55,n/900*(o.userData.weight||1));
   if(o.isLineSegments){c.beginPath();for(let i=0;i<p.length;i+=6){if(Math.abs(p[i+2])>1||Math.abs(p[i+5])>1)continue;c.moveTo(p[i],p[i+1]);c.lineTo(p[i+3],p[i+4]);this.stats.segments++}c.stroke()}
   else if(o.isMesh){const index=o.geometry.index?.array;const total=index?index.length:p.length/3;c.beginPath();for(let i=0;i<total;i+=3){const ia=(index?index[i]:i)*3,ib=(index?index[i+1]:i+1)*3,ic=(index?index[i+2]:i+2)*3;if(Math.abs(p[ia+2])>1||Math.abs(p[ib+2])>1||Math.abs(p[ic+2])>1)continue;if((p[ib]-p[ia])*(p[ic+1]-p[ia+1])-(p[ib+1]-p[ia+1])*(p[ic]-p[ia])>=0)continue;c.moveTo(p[ia],p[ia+1]);c.lineTo(p[ib],p[ib+1]);c.lineTo(p[ic],p[ic+1]);c.closePath();this.stats.triangles++}c.fill()}
  }
  this.stats.depth_span=Number.isFinite(minZ)?maxZ-minZ:0;c.globalAlpha=1;
 }
 dispose(){if(this.disposed)return;this.disposed=true;this.buffers.clear();this.order.length=0;this.ctx.clearRect(0,0,this.canvas.width,this.canvas.height)}
}
