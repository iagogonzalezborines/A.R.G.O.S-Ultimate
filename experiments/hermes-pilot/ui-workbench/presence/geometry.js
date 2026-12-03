// A single reusable assembly. Every part has 3D vertices, depth and a common Z axis.
// Public source exports avoid bundling the unused WebGL shader library.
import {Scene} from 'three/src/scenes/Scene.js';
import {Group} from 'three/src/objects/Group.js';
import {PerspectiveCamera} from 'three/src/cameras/PerspectiveCamera.js';
import {BufferGeometry} from 'three/src/core/BufferGeometry.js';
import {Float32BufferAttribute} from 'three/src/core/BufferAttribute.js';
import {Mesh} from 'three/src/objects/Mesh.js';
import {MeshBasicMaterial} from 'three/src/materials/MeshBasicMaterial.js';
import {LineSegments} from 'three/src/objects/LineSegments.js';
import {LineBasicMaterial} from 'three/src/materials/LineBasicMaterial.js';
import {EdgesGeometry} from 'three/src/geometries/EdgesGeometry.js';
import {BoxGeometry} from 'three/src/geometries/BoxGeometry.js';
import {DoubleSide} from 'three/src/constants.js';
function geometry(values){const g=new BufferGeometry();g.setAttribute('position',new Float32BufferAttribute(values,3));return g}
function arc(radius,start,length,z=0,steps=64){const a=[];for(let i=0;i<steps;i++){for(const k of [i,i+1]){const q=start+k/steps*length;a.push(radius*Math.cos(q),radius*Math.sin(q),z)}}return geometry(a)}
function band(radius,width,depth,steps=48,start=0,sweep=Math.PI*2){const faces=[],edges=[],r0=radius-width/2,r1=radius+width/2,d=depth/2;function tri(a,b,c){faces.push(...a,...b,...c)}function quad(a,b,c,d){tri(a,b,c);tri(a,c,d)}function line(a,b){edges.push(...a,...b)}
 for(let i=0;i<steps;i++){const a=start+i/steps*sweep,b=start+(i+1)/steps*sweep,point=(r,q,z)=>[r*Math.cos(q),r*Math.sin(q),z];const af=point(r0,a,d),bf=point(r0,b,d),cf=point(r1,b,d),df=point(r1,a,d),ab=point(r0,a,-d),bb=point(r0,b,-d),cb=point(r1,b,-d),db=point(r1,a,-d);quad(af,df,cf,bf);quad(ab,bb,cb,db);quad(df,db,cb,cf);line(df,cf);line(db,cb);if(i%8===0)line(df,db)}
 return {surface:geometry(faces),edges:geometry(edges)};
}
export function assembly(){
 const scene=new Scene(),root=new Group(),camera=new PerspectiveCamera(34,1,1,5000);camera.position.z=1475;camera.updateMatrixWorld();scene.add(root);
 const line=new LineBasicMaterial({color:0x6a9d9d,transparent:true,opacity:.44});
 const bright=new LineBasicMaterial({color:0x92d8c9,transparent:true,opacity:.85});
 const secondaryAccent=new LineBasicMaterial({color:0x549ca7,transparent:true,opacity:.7});
 const surface=new MeshBasicMaterial({color:0x326068,transparent:true,opacity:.055,side:DoubleSide,depthWrite:false});
 const marker=new LineBasicMaterial({color:0xaddfd7,transparent:true,opacity:.6});
 const brightFill=new MeshBasicMaterial({color:0x539f99,transparent:true,opacity:0,side:DoubleSide,depthWrite:false});
 const parts=[],objects=[],geometries=new Set(),materials=new Set([line,bright,secondaryAccent,surface,marker,brightFill]);
 function add(parent,g,m,fill=false){geometries.add(g);const o=fill?new Mesh(g,m):new LineSegments(g,m);parent.add(o);objects.push(o);return o}
 for(let i=0;i<7;i++){const group=new Group();root.add(group);const radius=i<5?238+i*23:i===5?205:186,body=band(radius,i===1?8:5,22);const fill=add(group,body.surface,surface,true);add(group,body.edges,line);const highlight=add(group,arc(radius+2.5,i*.73,i%2?.44:.8,11,24),i%2?secondaryAccent:bright);const strip=band(radius,12,22,14,i*.73,i%2?.44:.8);add(group,strip.surface,brightFill,true);parts.push({group,radius,fill,highlight})}
 const ticks=new Group();root.add(ticks);const values=[];for(let i=0;i<180;i++){const a=i/180*Math.PI*2,r=344,len=i%15===0?17:i%5===0?10:4;values.push(Math.cos(a)*r,Math.sin(a)*r,0,Math.cos(a)*(r+len),Math.sin(a)*(r+len),0)}add(ticks,geometry(values),line);
 const detail=[];for(const radius of [225,272,306])detail.push(add(root,arc(radius,0,Math.PI*2,0,90),radius===225?line:secondaryAccent));
 const accents=[];for(let i=0;i<4;i++)accents.push(add(root,arc(i%2?306:272,i*1.75,i%2?.42:.77,.6,32),i%2?secondaryAccent:bright));
 const marks=[];for(let i=0;i<4;i++){const a=i*Math.PI/2;marks.push(Math.cos(a)*220,Math.sin(a)*220,0,Math.cos(a)*385,Math.sin(a)*385,0)}const corners=[];for(const sx of [-1,1])for(const sy of [-1,1])corners.push(sx*368,sy*336,0,sx*368,sy*368,0,sx*368,sy*368,0,sx*336,sy*368,0);const technical=new Group();root.add(technical);add(technical,geometry([...marks,...corners]),line);
 const boxes=[],boxGeometry=new BoxGeometry(32,18,23),boxEdges=new EdgesGeometry(boxGeometry);geometries.add(boxGeometry);for(let i=0;i<12;i++){const group=new Group();parts[3].group.add(group);add(group,boxGeometry,surface,true);add(group,boxEdges,marker);boxes.push(group)}
 const scanner=new Group();root.add(scanner);add(scanner,arc(230,0,Math.PI*2,0,64),bright);const scan=[];for(let i=-2;i<=2;i++){const y=i*65,x=Math.sqrt(230*230-y*y);scan.push(-x,y,0,x,y,0)}add(scanner,geometry(scan),line);
 return {scene,root,camera,parts,ticks,detail,accents,technical,boxes,scanner,objects,materials,geometries,line,bright,secondaryAccent,surface,marker,brightFill,dispose(){for(const g of geometries)g.dispose();for(const m of materials)m.dispose();root.clear();scene.clear();objects.length=0;parts.length=0;boxes.length=0;geometries.clear();materials.clear()}};
}
